"""Opportunity service — stage transitions, close-won (with provisional), close-lost,
down-size, goal tagging, partners. Iron Rule 4 enforced.

Spec: §05.05, §05.06, §05.07, §05.08, §05.13.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import Conflict, DegradedMode, NotFound, Validation
from src.core.logging import get_logger
from src.models.document import Document, DocumentEntityType
from src.models.goal import OpportunityGoalTag
from src.models.lead import Lead, LeadStatus, SqlStatus
from src.models.opportunity import (
    ClosedLostReason,
    CloseOutcome,
    EngagementType,
    OppHeat,
    Opportunity,
    OpportunityPartner,
    OppStage,
    OppSubStatus,
    PartnerType,
)
from src.models.target_bob_forecast import DownSizeEvent, SalesForecast
from src.services.aggregation import (
    DEFAULT_MAX_BUCKETS,
    Bucket,
    SummaryDimension,
    assemble_summary,
    resolve_bucket_labels,
)
from src.services.base import DELETE_ROLES, PIPELINE_WRITE_ROLES, TenantScopedService
from src.services.booked_amount import (
    SOURCE_REP_ENTRY,
    booked_amount,
    booked_amount_sql,
    clear_won_amount,
    set_won_amount,
)
from src.services.stage_transitions import (
    validate_close_won,
    validate_close_won_evidence,
    validate_revert_won,
    validate_stage_transition,
)

log = get_logger(__name__)


def _short_id() -> str:
    """Human-readable short ID. Format: OPP-{6 hex}. UNIQUE per org."""
    return f"OPP-{secrets.token_hex(3).upper()}"


def _as_list(v):
    """Normalize a single value or list into a list (for ``col.in_([...])``).
    A single value stays byte-equivalent to the old ``col == value`` path."""
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


#: The most reasons one win may cite. Not a storage limit — a UI/analysis one:
#: past a handful the answer stops being a cause and becomes a shrug, and the
#: Win/Loss report degenerates. Extra entries are DROPPED, not silently merged.
#: The bucket a deal with NO region falls into on any by-region breakdown.
#:
#: Those deals used to be skipped outright, which on the production book meant
#: 427 of 488 deals — $93M of $103.8M — vanished from the Revenue Attainment
#: region table with nothing on screen to say so.
#:
#: The NULLs themselves are DELIBERATE: `bulk_import_service` records the org's
#: 2026-09-09 ruling that "a wrong region is invisible in the data in a way an
#: empty one is not. NULL says 'unknown' and means it." The stated cost was
#: invisibility to REGION-SCOPED roles. A report aggregated BY region dropping
#: them for everyone — including an org_admin who is not region-scoped at all —
#: was never part of that trade. So they are shown, not assigned a territory
#: nobody chose.
#:
#: The label pairs both words on purpose. "Global" is what the rest of the app
#: already displays for a region-less record (`frontend/src/lib/api/adapters.ts`
#: falls back to it in five places), so the name matches what users already
#: see; "(Unassigned)" is appended because "Global" ALONE reads as a deliberate
#: worldwide territory, which is precisely what sent people hunting through
#: Settings for a "Global" region that has never existed.
#:
#: It is also a FILTER value: a user narrowing the region table to this
#: bucket sends it back, and SQL `IN` never matches NULL, so the query
#: builder below has to translate it rather than bind it as a uuid.
UNASSIGNED_REGION_ID = "unassigned"
UNASSIGNED_REGION_NAME = "Global (Unassigned)"

MAX_WON_REASONS = 8


def _clean_won_reasons(raw: list[str] | None) -> list[str]:
    """Normalise a multi-select win-reason capture.

    Trims, drops blanks, de-duplicates CASE-INSENSITIVELY while preserving the
    first spelling and the user's order, and caps the count. Case-insensitive
    because the same reason arriving as "Competitive Pricing" and "competitive
    pricing" would otherwise be two rows in every breakdown — the exact defect
    that made a delimited string unusable.
    """
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        value = item.strip()[:255]
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
        if len(out) >= MAX_WON_REASONS:
            break
    return out


def region_filter_condition(region_id):
    """Translate a region filter value into ONE SQL predicate, sentinel and all.

    The ONLY place that knows `UNASSIGNED_REGION_ID` means `IS NULL`. It has to
    be one place: SQL `IN` never matches NULL, so a second implementation that
    forgot would not raise -- it would return an empty result for the largest
    bucket in the book and look like "no data". (Binding the non-uuid sentinel
    into a uuid column would raise, which is the kinder of the two failures.)

    Accepts a single value or a list, and ORs the halves so "EMEA or no region"
    is one filter. Returns None when nothing was asked for.
    """
    regions = _as_list(region_id)
    if not regions:
        return None
    real = [r for r in regions if str(r) != UNASSIGNED_REGION_ID]
    conds = []
    if real:
        conds.append(Opportunity.region_id.in_(real))
    if len(real) < len(regions):  # the sentinel was among them
        conds.append(Opportunity.region_id.is_(None))
    return conds[0] if len(conds) == 1 else or_(*conds)

def _build_list_conditions(
    *, stage, owner_user_id, account_id, service_offering_id,
    close_outcome, heat, engagement_type, region_id, has_promise, open_only, q,
    close_from=None, close_to=None, outcome_from=None, outcome_to=None,
    tcv_min=None, tcv_max=None, prob_min=None, prob_max=None,
    booked_min=None, booked_max=None,
    date_from=None, date_to=None,
    name_contains=None, account_contains=None,
    primary_contact_id=None,
):
    """Build the value-filter WHERE expressions for ``list()`` ONCE, so the page
    and count queries stay identical (CTO-REVIEW-V1 M-7). Each categorical filter
    may be a single value or a list (multi-value) — a single value yields
    ``col.in_([one])`` which is equivalent to the old ``col == value``.
    """
    conds = []
    stages = _as_list(stage)
    outcomes = _as_list(close_outcome)
    # Stage / outcome. `stage` (open stages) and `close_outcome` may each carry
    # several values; when BOTH are present they combine with OR — "open deals in
    # these stages OR closed deals with these outcomes" — since a deal cannot
    # satisfy an open stage (close_outcome IS NULL) and an outcome at once.
    # open_only scopes an open-stage filter to genuinely-open deals (closed deals
    # retain their last open stage — OppStage has no closed member).
    stage_or = []
    if stages:
        c = Opportunity.stage.in_(stages)
        if open_only:
            c = and_(c, Opportunity.close_outcome.is_(None))
        stage_or.append(c)
    if outcomes:
        stage_or.append(Opportunity.close_outcome.in_(outcomes))
    if stage_or:
        conds.append(stage_or[0] if len(stage_or) == 1 else or_(*stage_or))
    elif open_only:
        conds.append(Opportunity.close_outcome.is_(None))
    owners = _as_list(owner_user_id)
    if owners:
        conds.append(Opportunity.owner_user_id.in_(owners))
    accounts = _as_list(account_id)
    if accounts:
        conds.append(Opportunity.account_id.in_(accounts))
    # The deal's PRIMARY contact, by id (the Contact column's multi-select).
    # Deliberately NOT "any contact who touched the deal": the column shows the
    # primary contact, so a funnel in that header must narrow on the same thing
    # it displays or it is answering a question the user did not ask. Deals with
    # no primary contact match no contact filter -- there is nothing to match,
    # and the dash in the column already says so.
    contacts = _as_list(primary_contact_id)
    if contacts:
        conds.append(Opportunity.primary_contact_id.in_(contacts))
    offerings = _as_list(service_offering_id)
    if offerings:
        conds.append(Opportunity.service_offering_id.in_(offerings))
    # Expected-close window, half-open [from, to) so month/quarter boundaries
    # cannot double-count a deal. This is the STAGE-INDEPENDENT lens: a deal in
    # Proposing with a close date this quarter belongs here, which is exactly
    # why the "Closing this quarter" KPI (4) legitimately differs from the
    # Closing-stage funnel deck (3) — the KPI counts by DATE, the deck by STAGE.
    if close_from is not None:
        conds.append(Opportunity.expected_close_date >= close_from)
    if close_to is not None:
        conds.append(Opportunity.expected_close_date < close_to)
    # Outcome window — WHEN a deal was actually decided (close_outcome_at), the
    # lens the "Won this period" KPI counts on. Without it, drilling that tile
    # showed every win ever recorded, not the period's wins.
    if outcome_from is not None:
        conds.append(Opportunity.close_outcome_at >= outcome_from)
    if outcome_to is not None:
        conds.append(Opportunity.close_outcome_at < outcome_to)
    # CREATED window — "when did this deal enter the book", the lens the
    # toolbar's Created control drives. Leads has had this since it shipped;
    # opportunities had no created filter at any layer, so the Created column
    # could be sorted but never narrowed.
    #
    # INCLUSIVE ON BOTH ENDS, and deliberately NOT the half-open shape of the
    # two windows above. Those are period drill-throughs where the caller
    # passes a first-of-next-month boundary and half-open is what stops a deal
    # being counted in two quarters. This one is a HUMAN picking two dates, and
    # "to the 13th" has to include the 13th. `parse_utc_bound(..., end_of_day)`
    # carries that: the upper bound becomes the last instant of the chosen
    # local day, so `<=` includes everything created on it.
    #
    # Identical to `lead_service`'s window on purpose — same control, same
    # words on screen, so the two pages cannot disagree about what "created
    # between X and Y" means.
    from src.services.timezone import parse_utc_bound

    _created_from = parse_utc_bound(date_from, end_of_day=False)
    _created_to = parse_utc_bound(date_to, end_of_day=True)
    if _created_from is not None:
        conds.append(Opportunity.created_at >= _created_from)
    if _created_to is not None:
        conds.append(Opportunity.created_at <= _created_to)
    # Amount window -- INCLUSIVE on both ends, unlike the date windows above.
    # "value at most 250,000" has to include a row worth exactly 250,000, so
    # this is [min, max] and the params are named _min/_max rather than
    # _from/_to, which everywhere else in this codebase mean the half-open
    # shape. Reusing those names would make the upper bound read exclusive.
    #
    # Compared AS STORED, with no FX conversion: the amount carries its own
    # currency column and there is no base-currency amount on the row, so a
    # converted comparison would need dated rates per row -- rule 5 keeps money
    # math out of ad-hoc queries. Same ruling entity_kpis_service already
    # records for total_tcv: expose the spread, never silently add dollars to
    # euros. A row with NO amount satisfies neither bound and drops out, which
    # is correct; the filter control says so rather than letting it look like a
    # bug. An inverted range (min > max) yields nothing and cannot error --
    # each bound is appended independently, exactly as the date bounds are.
    if tcv_min is not None:
        conds.append(Opportunity.tcv_amount >= tcv_min)
    if tcv_max is not None:
        conds.append(Opportunity.tcv_amount <= tcv_max)
    # Probability window -- INCLUSIVE [min, max], same shape as the amount
    # window above, but with one difference that matters:
    #
    # probability_pct is NOT NULL (default 0), so unlike tcv_amount no row ever
    # drops out for lacking a value. Instead the CLOSED rows are pinned --
    # close_won sets 100 and close_lost sets 0 -- so a bare `prob_min=70`
    # matches every won deal ever recorded, not just the live ones the caller
    # almost certainly meant. That is left as literal behaviour on purpose: a
    # bound that silently also applied `open_only` would be a filter doing
    # something the caller did not ask for. The affordance carries the warning
    # instead, and the "High Probability" chip -- whose own tooltip says
    # "active deals (not closed)" -- passes open_only explicitly alongside it.
    if prob_min is not None:
        conds.append(Opportunity.probability_pct >= prob_min)
    if prob_max is not None:
        conds.append(Opportunity.probability_pct <= prob_max)
    # CLOSED-AMOUNT window (RD §H) -- INCLUSIVE [min, max], and the ONE range
    # filter here that narrows the population as well as the value. Two
    # decisions worth stating, because it looks inconsistent with the two
    # windows above until you see why.
    #
    # 1. It bounds `booked_amount_sql()` -- the COALESCE -- not `won_amount`.
    #    A won deal that captured nothing books its pursuit estimate, and the
    #    grid's Closed Amount cell shows that estimate (muted, marked "est.").
    #    Bounding the raw column would silently omit exactly those rows, so a
    #    ">= 100k" filter would hide a won deal displaying 150k. Same reason the
    #    `booked` SORT uses the COALESCE: a filter that disagrees with the
    #    column it filters is read as a broken table, not as a subtlety.
    #
    # 2. It pins the outcome to WON / WON_PROVISIONAL. This is deliberately
    #    UNLIKE the probability window, whose comment above argues for literal
    #    bounds -- and the difference is real. A literal bound here would match
    #    OPEN deals, because COALESCE falls back to their estimate, and the
    #    Closed Amount cell for an open deal is an em-dash. "Is this open
    #    deal's closed amount over 100k" is not a question with a wrong answer;
    #    it is a category error, and the outcome pin is what makes the filter
    #    mean what its label says. The affordance states it, and pairing this
    #    with `close_outcome=lost` correctly returns nothing rather than
    #    pretending a lost deal closed at a value.
    #
    # Provisional wins are INCLUDED: a verbal win did close at an amount, and
    # the column shows it. H-8 governs what counts as booked REVENUE in the
    # ledgers, not what a grid filter can see.
    if booked_min is not None or booked_max is not None:
        booked_expr, _ = booked_amount_sql()
        conds.append(
            Opportunity.close_outcome.in_(
                [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
            )
        )
        if booked_min is not None:
            conds.append(booked_expr >= booked_min)
        if booked_max is not None:
            conds.append(booked_expr <= booked_max)
    heats = _as_list(heat)
    if heats:
        conds.append(Opportunity.heat.in_(heats))
    engagements = _as_list(engagement_type)
    if engagements:
        conds.append(Opportunity.engagement_type.in_(engagements))
    region_cond = region_filter_condition(region_id)
    if region_cond is not None:
        conds.append(region_cond)
    if has_promise is not None:
        conds.append(Opportunity.has_promise.is_(has_promise))
    if q and q.strip():
        like = f"%{q.strip()}%"
        # The Opportunities search box offers "deal name or account", and the
        # account half was missing — searching a customer's name returned
        # nothing. An EXISTS rather than a join so it cannot duplicate rows or
        # disturb the sort joins the caller may add.
        from src.models.account import Account as _AcctQ

        conds.append(
            Opportunity.name.ilike(like)
            | Opportunity.short_id.ilike(like)
            | select(_AcctQ.id)
            .where(_AcctQ.id == Opportunity.account_id)
            .where(_AcctQ.name.ilike(like))
            .exists()
        )
    # PER-COLUMN text filters, driven by the funnel on each text column header.
    #
    # Deliberately NOT `q` with a different name. `q` is the toolbar's keyword
    # box and matches ACROSS name, short id and account at once — useful when
    # you half-remember something, useless when you want "the account column
    # contains Contoso" and the deal name happens to contain it too. A column
    # filter has to narrow THAT column or the header funnel is lying about what
    # it does. The two compose: `q` AND name_contains AND account_contains.
    if name_contains and name_contains.strip():
        conds.append(Opportunity.name.ilike(f"%{name_contains.strip()}%"))
    if account_contains and account_contains.strip():
        from src.models.account import Account as _AcctCol

        # EXISTS for the same reason the keyword branch uses one: a join here
        # could duplicate rows and would collide with the sort joins `list()`
        # adds for the Account column.
        conds.append(
            select(_AcctCol.id)
            .where(_AcctCol.id == Opportunity.account_id)
            .where(_AcctCol.name.ilike(f"%{account_contains.strip()}%"))
            .exists()
        )
    return conds


def _list_filter_signature() -> tuple[frozenset[str], dict[str, Any]]:
    """The filter vocabulary of ``list()``, READ OFF ``_build_list_conditions``.

    Derived rather than hand-maintained so ``summarize()`` cannot drift from
    ``list()``: a filter added to the builder is immediately accepted by both,
    and a filter name that does not exist is REFUSED rather than silently
    ignored — the exact failure mode (a structured argument quietly dropped)
    that made the old tool schema untrustworthy.
    """
    import inspect

    params = inspect.signature(_build_list_conditions).parameters
    names = frozenset(n for n in params if n != "self")
    defaults = {
        n: (None if p.default is inspect.Parameter.empty else p.default)
        for n, p in params.items()
        if n != "self"
    }
    return names, defaults


LIST_FILTER_NAMES, _LIST_FILTER_DEFAULTS = _list_filter_signature()


def _account_name_sql() -> Any:
    """The customer's NAME as a sortable expression (UAT: Account A-Z / Z-A).

    A correlated scalar subquery rather than a join, for the same reason the
    account-name SEARCH above is an EXISTS: `list()` builds one statement
    carrying all three Iron-Rule-4 layers, and a join would make that
    construction differ by sort key. This is a primary-key lookup per candidate
    row, which at this scale costs nothing; if the row counts ever make a hash
    join worth it, `lead_service.py`'s `sort_key == "account"` branch is the
    drop-in swap.

    `opportunities.account_id` is NOT NULL, so every deal has exactly one name
    here — no NULL cluster at either end, unlike the same sort on leads (where
    a net-new-company lead has no account row to read a name from).
    """
    from src.models.account import Account as _AcctS

    return (
        select(_AcctS.name)
        .where(_AcctS.id == Opportunity.account_id)
        .scalar_subquery()
    )


def _owner_name_sql() -> Any:
    """The owner's NAME as a sortable expression.

    Same correlated-subquery shape as `_account_name_sql` above, and for the
    same reason: the grid shows a person's name while the row carries only
    `owner_user_id`, so sorting on the raw FK would order deals by a random
    UUID under a column that reads "Owner".

    Added for parity with the Leads grid, where Owner has always been
    sortable. The two grids are the same screen to a user, and a column that
    sorts on one and not the other reads as a broken column rather than a
    deliberate difference.

    `owner_user_id` is NOT NULL on opportunities, so there is no NULL cluster
    to reason about at either end.
    """
    from src.models.user import User as _UserS

    return (
        select(_UserS.first_name + " " + _UserS.last_name)
        .where(_UserS.id == Opportunity.owner_user_id)
        .scalar_subquery()
    )


class OpportunityService(TenantScopedService):
    # Grid sort allowlist — maps a safe public key to a real column. Anything
    # not here falls back to created_at (no SQL-injection surface, never errors).
    _SORT_COLUMNS: ClassVar[dict[str, str]] = {
        "name": "name",
        "tcv": "tcv_amount",
        "close_date": "expected_close_date",
        "probability": "probability_pct",
        "stage": "stage",
        "heat": "heat",
        "created": "created_at",
        "updated": "updated_at",
    }
    # Sort keys that resolve to a computed EXPRESSION rather than a column.
    #
    # Separate from `_SORT_COLUMNS` because `getattr(Opportunity, name)` cannot
    # express a COALESCE. And it has to be the COALESCE, not `won_amount`
    # alone: the grid's "Closed Amount" cell falls back to the estimate when
    # nothing was captured, so sorting on the raw column would file every
    # uncaptured win under NULL — beneath every captured one — while showing a
    # real number. A sort that disagrees with the column it sorts reads as a
    # broken table, not as a subtlety.
    # `account` is here for the same structural reason: the grid shows the
    # customer's NAME, but the row only carries `account_id`, and a sort on the
    # raw FK would order deals by a random UUID while displaying names — the
    # exact defect that got `industry` un-sorted on the Accounts grid.
    _SORT_EXPRESSIONS: ClassVar[dict[str, Callable[[], Any]]] = {
        "booked": lambda: booked_amount_sql()[0],
        "account": _account_name_sql,
        "owner": _owner_name_sql,
    }

    async def list(
        self,
        *,
        stage: OppStage | list[OppStage] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: Primary contact(s), BY ID (multi-select) -- see the note in the
        #: condition builder for why this is the primary contact only.
        primary_contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        service_offering_id: uuid.UUID | list[uuid.UUID] | None = None,
        close_outcome: CloseOutcome | list[CloseOutcome] | None = None,
        heat: OppHeat | list[OppHeat] | None = None,
        engagement_type: EngagementType | list[EngagementType] | None = None,
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        has_promise: bool | None = None,
        open_only: bool = False,
        q: str | None = None,
        #: Expected-close window, half-open [from, to). Lets a period-scoped KPI
        #: ("4 due to close this quarter") drill to exactly the deals it counted.
        close_from: date | None = None,
        close_to: date | None = None,
        outcome_from: datetime | None = None,
        outcome_to: datetime | None = None,
        #: Expected-TCV window, INCLUSIVE [min, max]. Money, not a period, so
        #: unlike the close/outcome windows above both ends are inclusive --
        #: see _build_list_conditions. Either bound may stand alone.
        tcv_min: Decimal | None = None,
        tcv_max: Decimal | None = None,
        booked_min: Decimal | None = None,
        booked_max: Decimal | None = None,
        #: Probability window, INCLUSIVE [min, max], 0..100. See the note at the
        #: filter: closed deals are pinned to 100/0, so this is not by itself a
        #: "live deals" filter.
        prob_min: int | None = None,
        prob_max: int | None = None,
        #: CREATED window (yyyy-mm-dd strings), INCLUSIVE both ends. Named
        #: `date_from`/`date_to` to match `LeadService.list` exactly — it is the
        #: same toolbar control on the other page and must mean the same thing.
        date_from: str | None = None,
        date_to: str | None = None,
        #: Per-COLUMN text filters (the header funnels). Narrow one column each,
        #: unlike `q` which spans name + short id + account.
        name_contains: str | None = None,
        account_contains: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Opportunity], int]:
        # Iron Rule 4 — all three layers (tenancy + region + restricted-partner).
        stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        # Value filters (stage/outcome OR-combined, IN-lists elsewhere) are built
        # ONCE and applied to BOTH the page and count queries so they match.
        conds = _build_list_conditions(
            stage=stage, owner_user_id=owner_user_id, account_id=account_id,
            service_offering_id=service_offering_id, close_outcome=close_outcome,
            heat=heat, engagement_type=engagement_type, region_id=region_id,
            has_promise=has_promise, open_only=open_only, q=q,
            close_from=close_from, close_to=close_to,
            outcome_from=outcome_from, outcome_to=outcome_to,
            tcv_min=tcv_min, tcv_max=tcv_max,
            prob_min=prob_min, prob_max=prob_max,
            booked_min=booked_min, booked_max=booked_max,
            date_from=date_from, date_to=date_to,
            name_contains=name_contains, account_contains=account_contains,
            primary_contact_id=primary_contact_id,
        )
        for c in conds:
            stmt = stmt.where(c)
        # Sort: allowlisted column + direction; unknown → created_at (safe).
        sort_key = (sort or "").strip().lower()
        if sort_key in self._SORT_EXPRESSIONS:
            sort_col = self._SORT_EXPRESSIONS[sort_key]()
        else:
            # Unknown keys fall back to created_at — the allowlist is what
            # keeps this free of any SQL-injection surface.
            sort_col = getattr(
                Opportunity, self._SORT_COLUMNS.get(sort_key, "created_at")
            )
        sort_col = sort_col.asc() if str(order).lower() == "asc" else sort_col.desc()
        # `id` tiebreaker: rows sharing the sort value (e.g. a bulk import's
        # identical created_at) otherwise paginate non-deterministically —
        # the same row on two pages while another row never appears.
        stmt = stmt.order_by(sort_col, Opportunity.id).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()

        # The count applies the SAME filters as the page (CTO-REVIEW-V1 M-7):
        # scope-only counting made every filtered list report the unfiltered
        # total and over-page.
        total_stmt = (
            select(func.count(Opportunity.id))
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        total_stmt = self.apply_region_scope(total_stmt, Opportunity.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Opportunity.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(
            total_stmt, Opportunity.account_id
        )
        for c in conds:
            total_stmt = total_stmt.where(c)
        total = int((await self.session.execute(total_stmt)).scalar_one() or 0)
        return list(items), total

    #: What a summary may be grouped by — the ONE place the answer to "can this
    #: be broken down by X" lives, replacing a refusal list that lived in the
    #: query executor and a bucketing function that could not see the database.
    #:
    #: `account` and `region` are here because the capability has never existed
    #: on any branch (D27): `pipeline_query.bucket_of` refused them, and before
    #: that it returned "all" — the grand total presented under one account's
    #: name, which is how a confidently wrong number gets shipped.
    _SUMMARIZE_DIMENSIONS: ClassVar[dict[str, SummaryDimension]] = {
        "stage": SummaryDimension(
            expr=lambda: Opportunity.stage,
            order=tuple(s.value for s in OppStage),
        ),
        "heat": SummaryDimension(expr=lambda: Opportunity.heat),
        "close_outcome": SummaryDimension(
            expr=lambda: Opportunity.close_outcome, null_label="open"
        ),
        "engagement_type": SummaryDimension(
            expr=lambda: Opportunity.engagement_type
        ),
        "owner": SummaryDimension(
            expr=lambda: Opportunity.owner_user_id, labels="user"
        ),
        "account": SummaryDimension(
            expr=lambda: Opportunity.account_id,
            labels="account",
            cite_kind="account",
        ),
        "region": SummaryDimension(
            expr=lambda: Opportunity.region_id, labels="region"
        ),
        "service_offering": SummaryDimension(
            expr=lambda: Opportunity.service_offering_id, labels="offering"
        ),
        "currency": SummaryDimension(expr=lambda: Opportunity.tcv_currency),
        "close_month": SummaryDimension(
            expr=lambda: func.date_trunc(
                "month", Opportunity.expected_close_date
            ),
            null_label="(no close date)",
        ),
    }

    async def summarize(
        self,
        *,
        group_by: str = "stage",
        include_weighted: bool = True,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
        **filters: Any,
    ) -> dict[str, Any]:
        """Group the SCOPED, FILTERED opportunity population — in the database.

        The sibling of ``list()``: the same Iron-Rule-4 scope and the same
        filters (both build them through ``_build_list_conditions``, so a
        summary and the list it drills into can never disagree), but aggregated
        over the FULL population instead of counted in Python over a capped
        fetch.

        That cap is the defect this exists to end. The old summary shape
        fetched 2,000 rows, wrote the true total into `_`, and returned the
        figure with no truncation flag (D26) — so on any org past the cap,
        "pipeline by stage" was a sample presented as the answer.

        **Money is summed only WITHIN one currency.** Every measure comes back
        keyed by currency and nothing here adds across them; FX conversion
        belongs to ``FxRateService`` and the weighting formula to the Formula
        Library, which this consumes (rule 5) rather than re-derives in SQL.
        """
        dim = self._SUMMARIZE_DIMENSIONS.get(group_by)
        if dim is None:
            raise Validation(
                f"Opportunities cannot be grouped by {group_by!r}. Supported: "
                + ", ".join(sorted(self._SUMMARIZE_DIMENSIONS))
                + "."
            )
        unknown = sorted(set(filters) - LIST_FILTER_NAMES)
        if unknown:
            # Refused, never ignored: a filter the caller believes is applied
            # but that is silently dropped returns the WHOLE population wearing
            # the label of a narrow one.
            raise Validation(
                f"Unknown opportunity filter(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(sorted(LIST_FILTER_NAMES))}."
            )
        conds = _build_list_conditions(**{**_LIST_FILTER_DEFAULTS, **filters})
        key = dim.expr()

        async def _scoped(stmt):
            # Iron Rule 4 — all three layers, on every statement this builds.
            stmt = stmt.where(Opportunity.org_id == self.org_id).where(
                Opportunity.is_deleted.is_(False)
            )
            stmt = self.apply_region_scope(stmt, Opportunity.region_id)
            stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
            stmt = await self.apply_restricted_partner_scope(
                stmt, Opportunity.account_id
            )
            for c in conds:
                stmt = stmt.where(c)
            return stmt

        # Two money measures, never one (RD §H / H-8). `tcv` is the pursuit
        # ESTIMATE; `booked` is what the won deals actually closed at, through
        # the same COALESCE the grid's Closed Amount column and the `booked`
        # sort use — a won deal that captured nothing books its estimate, and
        # one that captured a real figure books that. Summing the estimate for
        # a won population would answer "what did we win" with what we hoped
        # to win, and it would disagree with the column the user is reading.
        booked_expr, _ = booked_amount_sql()
        won_only = Opportunity.close_outcome.in_(
            [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
        )
        agg = await _scoped(
            select(
                key.label("bucket_key"),
                Opportunity.tcv_currency,
                func.count(Opportunity.id),
                func.coalesce(func.sum(Opportunity.tcv_amount), 0),
                func.coalesce(
                    func.sum(booked_expr).filter(won_only), 0
                ),
                func.coalesce(func.count(Opportunity.id).filter(won_only), 0),
            )
        )
        agg = agg.group_by(key, Opportunity.tcv_currency)
        buckets = [
            Bucket(
                key=k,
                currency=ccy,
                count=int(n or 0),
                value=Decimal(str(v or 0)),
                booked=Decimal(str(booked or 0)),
                won_count=int(won or 0),
            )
            for k, ccy, n, v, booked, won in (
                await self.session.execute(agg)
            ).all()
        ]

        if include_weighted:
            # The weighting FORMULA is not expressible here without re-deriving
            # it in SQL, which rule 5 forbids — so this fetches the three
            # columns it needs over the same full, scoped population and calls
            # the Formula Library, exactly as `cumulative_forecast` does. No
            # row cap: the population is bounded by the filters, not by a
            # fetch size.
            from src.services import revenue_formulas as rf

            pair_stmt = await _scoped(
                select(
                    key.label("bucket_key"),
                    Opportunity.tcv_currency,
                    Opportunity.tcv_amount,
                    Opportunity.probability_pct,
                )
            )
            pairs: dict[tuple[Any, Any], list[tuple[Decimal | None, int | None]]] = {}
            for k, ccy, amount, prob in (
                await self.session.execute(pair_stmt)
            ).all():
                pairs.setdefault((k, ccy), []).append((amount, prob))
            weighted_by_key = {
                pair_key: rf.weighted_pipeline(items)
                for pair_key, items in pairs.items()
            }
            for b in buckets:
                b.weighted = weighted_by_key.get((b.key, b.currency))

        labels: dict[uuid.UUID, str] = {}
        if dim.labels:
            labels = await resolve_bucket_labels(
                self.session,
                kind=dim.labels,
                ids=[b.key for b in buckets],
                org_id=self.org_id,
            )
        return assemble_summary(
            buckets,
            group_by=group_by,
            dimension=dim,
            labels=labels,
            max_buckets=max_buckets,
            measure="tcv",
            weighted_measure="weighted" if include_weighted else None,
            booked_measure="booked",
            bucket_noun=f"{group_by} groups",
        )

    async def get(self, opportunity_id: uuid.UUID) -> Opportunity:
        # Iron Rule 4 — all three layers. Cross-region or out-of-allow-list
        # access returns 404 (NotFound) to avoid leaking existence (§05.18).
        stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.id == opportunity_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        opp = (await self.session.execute(stmt)).scalar_one_or_none()
        if opp is None:
            raise NotFound("Opportunity not found.")
        return opp

    async def create(
        self,
        *,
        name: str,
        # NULLABLE since 0076, for IMPORTS ONLY: a Dynamics deal whose account
        # has not been migrated yet is still a real deal. `OpportunityCreate`
        # (the API body) still requires it, so no form or route can create a
        # customer-less deal — only the importer, which records the company the
        # file named in `source_account_name`.
        account_id: uuid.UUID | None,
        service_offering_id: uuid.UUID,
        region_id: uuid.UUID,
        tcv_currency: str,
        tcv_amount: Decimal | None = None,
        expected_close_date: date | None = None,
        primary_contact_id: uuid.UUID | None = None,
        originating_lead_id: uuid.UUID | None = None,
        engagement_type: EngagementType | None = None,
        rfp_flag: bool = False,
        poc_required: bool = False,
        heat: OppHeat = OppHeat.COLD,
        probability_pct: int = 0,
        has_promise: bool = True,
        owner_user_id: uuid.UUID | None = None,
        additional_service_offering_ids: list[uuid.UUID] | None = None,
    ) -> Opportunity:
        """`owner_user_id` defaults to the acting user (direct "+ New" create
        — the creator owns what they create). `convert_lead` overrides it
        with the LEAD's owner so a conversion performed by someone else
        (marketing/ops approving MQL/SQL, not the rep) never reassigns the
        deal to the converting actor."""
        # RBAC (2026-07-16): creating pipeline is a sales/ops action —
        # Marketing / Pre-Sales / Delivery are excluded. (convert_lead below
        # gates the same set before it reaches here, so a Marketing conversion
        # is refused at the door.)
        self.require_role(*PIPELINE_WRITE_ROLES)
        if not 0 <= probability_pct <= 100:
            raise Validation("probability_pct must be 0..100")
        # Iron Rule 4 write-side:
        # Region-scoped actors may not create in a foreign region.
        if not self.region_allows(region_id):
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Cannot create an opportunity outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        # ...and the TENANT layer, which the check above does not cover. The
        # region sat beside `service_offering_id` and `originating_lead_id`
        # below, both of which have always been `assert_in_org`'d — it was the
        # one FK on this call that never was (R-1).
        await self.assert_region_in_org(region_id)
        # Full write-side guard (F-06): org + region + partner allow-list.
        # Only when there IS an account: there is no FK to guard on a NULL, and
        # the guard 404s it ("Account not found."), which is how an imported
        # unlinked deal (0076) failed at commit while claiming its customer was
        # missing. Same shape as `ContactService.create`, whose account has
        # been nullable since 0065.
        if account_id is not None:
            await self.assert_account_visible(account_id)
        # Every other FK must belong to the actor's org too (F-06).
        from src.models.service_offering import ServiceOffering

        await self.assert_in_org(
            ServiceOffering, service_offering_id, label="Service offering"
        )
        if primary_contact_id is not None:
            # The contact must be on THIS deal's account, not just in-org —
            # which needs an account to compare against. An unlinked imported
            # deal (0076) cannot assert that, so a contact on one is refused
            # rather than accepted unchecked: an unverified contact FK is how
            # the buying committee and send-recipient logic get corrupted.
            if account_id is None:
                raise Validation(
                    "A deal with no account cannot carry a primary contact — "
                    "there is no account to check the contact against.",
                )
            await self.assert_contact_on_account(primary_contact_id, account_id)
        if originating_lead_id is not None:
            await self.assert_in_org(Lead, originating_lead_id, label="Lead")
        opp = Opportunity(
            org_id=self.org_id,
            short_id=_short_id(),
            name=name,
            account_id=account_id,
            primary_contact_id=primary_contact_id,
            originating_lead_id=originating_lead_id,
            owner_user_id=owner_user_id or self.actor.user_id,
            service_offering_id=service_offering_id,
            stage=OppStage.QUALIFYING,
            stage_changed_at=datetime.now(UTC),
            heat=heat,
            probability_pct=probability_pct,
            has_promise=has_promise,
            tcv_amount=tcv_amount,
            tcv_currency=tcv_currency,
            expected_close_date=expected_close_date,
            engagement_type=engagement_type,
            rfp_flag=rfp_flag,
            poc_required=poc_required,
            region_id=region_id,
        )
        self.session.add(opp)
        await self.session.flush()
        await self.write_audit(
            action="opportunity.created",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"name": name, "stage": opp.stage.value},
        )
        # Additional (non-primary) offerings — informational only; the primary
        # service_offering_id above still owns TCV / BoB / forecast. Dedupe and
        # drop the primary if it was also listed; validate each is in-org (F-06).
        if additional_service_offering_ids:
            from src.models.opportunity import OpportunityServiceOffering
            seen: set[uuid.UUID] = {service_offering_id}
            for off_id in additional_service_offering_ids:
                if off_id in seen:
                    continue
                seen.add(off_id)
                await self.assert_in_org(ServiceOffering, off_id, label="Service offering")
                self.session.add(OpportunityServiceOffering(
                    org_id=self.org_id, opportunity_id=opp.id, service_offering_id=off_id,
                ))
            await self.session.flush()
        await self._upsert_forecast(opp)
        return opp

    async def convert_lead(self, *, lead_id: uuid.UUID, **kwargs: Any) -> Opportunity:
        """Convert a SQL-approved lead into a Qualifying opportunity (FR-OQ-01).

        Iron Rule 4 — defer to LeadService.get() to inherit tenancy + region
        + restricted-partner scope. Cross-region or out-of-allow-list reads
        return 404.

        P1-M-1 closure: if the lead has NO `account_id`, the caller may
        provide an `auto_account_name` in kwargs. We create a minimal
        Account in the lead's region (dedup-check first) and use it.
        Otherwise we keep the prior strict behaviour and raise Validation.
        """
        # RBAC (2026-07-16): converting a lead CREATES pipeline — sales/ops
        # only (Marketing owns lead-gen, not opportunity creation).
        self.require_role(*PIPELINE_WRITE_ROLES)
        from src.schemas.account import AccountCreate
        from src.services.account_service import AccountService
        from src.services.lead_service import LeadService
        lead = await LeadService(self.session, self.actor).get(lead_id)
        # DISQUALIFIED is terminal — never becomes an opportunity. Defensive
        # belt-and-suspenders: the sql_status gate below already blocks the
        # normal disqualification path (sql_reject sets REJECTED), but a
        # disqualified lead whose sql_status somehow reads APPROVED must still
        # be refused (2026-07-06 domain-audit hardening).
        if lead.status == LeadStatus.DISQUALIFIED:
            raise Conflict("Lead is disqualified and cannot be converted.")
        if lead.sql_status != SqlStatus.APPROVED:
            raise Conflict("Lead must be SQL-approved before conversion.")
        if lead.converted_opportunity_id is not None:
            raise Conflict("Lead already converted.")
        if lead.account_id is None:
            # P1-M-1: auto-create a stub Account from the lead context. If the
            # caller didn't pass a name, fall back to the company the rep typed
            # at capture (0043 inline capture) so convert works in one click.
            auto_name = kwargs.pop("auto_account_name", None) or lead.company_name
            if not auto_name:
                raise Validation(
                    "Lead has no account_id; pass auto_account_name to create "
                    "a stub Account during conversion, or set lead.account_id "
                    "before calling convert_lead."
                )
            acct_svc = AccountService(self.session, self.actor)
            # Dedup-check first; if a high-similarity match exists, attach
            # to it instead of creating a fresh stub.
            candidates = await acct_svc.dedup_check(auto_name)
            if candidates and candidates[0].similarity >= 0.92:
                lead.account_id = candidates[0].id
                await self.write_audit(
                    action="lead.account_attached_via_dedup_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={
                        "matched_account_id": str(candidates[0].id),
                        "similarity": candidates[0].similarity,
                    },
                )
            else:
                new_acct = await acct_svc.create(
                    AccountCreate(
                        name=auto_name,
                        region_id=lead.region_id,
                        website=lead.company_website,
                        industry_type_id=lead.company_industry_type_id,
                        employee_count=lead.company_employee_count,
                        address_city=lead.company_city,
                        country=lead.company_country,
                    )
                )
                lead.account_id = new_acct.id
                await self.write_audit(
                    action="lead.account_auto_created_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={"new_account_id": str(new_acct.id), "name": auto_name},
                )
            await self.session.flush()

        # NOTES ARE REQUIRED TO CONVERT (org, 2026-08-25). The create FORM
        # already demands them, but a lead can reach here from an import, a
        # webhook or email capture, where `description` is legitimately null
        # because there was nobody to prompt. Conversion is where that stops
        # being acceptable: an opportunity is pipeline, worked by someone who
        # was not on the first call, and "what is the ask" has no other home.
        #
        # Enforced HERE rather than in the form because Ask StaffMind and the API
        # convert too, and a rule only one surface knows is not a rule.
        #
        # `lead_notes` is the way THROUGH, not a way around: it is written to
        # the lead, so the context lands on the record permanently instead of
        # satisfying a check and vanishing. An existing description is never
        # overwritten — what the rep wrote at capture wins over anything typed
        # into a convert dialog.
        supplied = (kwargs.pop("lead_notes", None) or "").strip()
        if not (lead.description or "").strip():
            if not supplied:
                raise Validation(
                    "This lead has no notes. Add what the ask is before "
                    "converting it — the opportunity is worked by people who "
                    "were not on the first call.",
                    details={"field": "lead_notes"},
                )
            lead.description = supplied
            await self.write_audit(
                action="lead.notes_added_on_convert",
                entity_type="leads",
                entity_id=lead.id,
                context={"chars": len(supplied), "reason": "required to convert"},
            )

        # Seed a Contact from the inline-captured person (0043) when the lead
        # wasn't linked to one — so the person the rep typed at capture isn't
        # re-keyed. Best-effort: a dup email / validation must not block the
        # convert (the opp simply keeps no primary contact, as before).
        seeded_contact_id: uuid.UUID | None = None
        if (
            lead.primary_contact_id is None
            and lead.account_id is not None
            and lead.contact_first_name
            and lead.contact_last_name
            and lead.contact_email
        ):
            from src.services.contact_service import ContactService
            try:
                contact = await ContactService(self.session, self.actor).create(
                    account_id=lead.account_id,
                    first_name=lead.contact_first_name,
                    last_name=lead.contact_last_name,
                    email=lead.contact_email,
                    phone=lead.contact_phone,
                    title=lead.contact_title,
                )
                lead.primary_contact_id = seeded_contact_id = contact.id
                await self.session.flush()
                await self.write_audit(
                    action="lead.contact_seeded_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={"contact_id": str(contact.id), "email": lead.contact_email},
                )
            except (Conflict, Validation):
                pass

        # Carry the lead's estimated_value + currency through to the
        # opportunity if the caller didn't supply their own. The router
        # always passes the body's tcv_amount / tcv_currency through —
        # which may be None when the convert modal didn't collect them —
        # so treat None as "not supplied" rather than "explicitly null".
        # The caller's non-None values still win (FR-OQ-02 lets the rep
        # refine the number at convert).
        if kwargs.get("tcv_amount") is None and lead.estimated_value is not None:
            kwargs["tcv_amount"] = lead.estimated_value
        if not kwargs.get("tcv_currency") and lead.currency:
            kwargs["tcv_currency"] = lead.currency

        # A freshly-converted lead has already shown buying intent (it was
        # SQL-approved), so it starts WARM rather than the default COLD.
        # A heat explicitly supplied by the convert flow still wins.
        if kwargs.get("heat") is None:
            kwargs["heat"] = OppHeat.WARM

        opp = await self.create(
            originating_lead_id=lead.id,
            account_id=lead.account_id,
            primary_contact_id=lead.primary_contact_id,
            region_id=lead.region_id,
            # The rep who sourced and worked the lead keeps the deal — the
            # converting actor (often marketing/ops clearing MQL/SQL, not
            # the rep) must never silently become the owner.
            owner_user_id=lead.owner_user_id,
            **kwargs,
        )
        lead.converted_opportunity_id = opp.id
        lead.status = LeadStatus.CONVERTED
        # Soft-delete the lead from active lists (FR-L-11)
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        await self._carry_documents_to_opportunity(lead=lead, opp=opp)
        await self._carry_research_to_records(lead=lead, new_contact_id=seeded_contact_id)
        await self.write_audit(
            action="lead.converted",
            entity_type="leads",
            entity_id=lead.id,
            context={"opportunity_id": str(opp.id)},
        )
        return opp

    async def _carry_research_to_records(
        self, *, lead: Lead, new_contact_id: uuid.UUID | None
    ) -> None:
        """Move the lead's research onto its account and the contact seeded from
        it (Ruling R11), so the company is not researched — and paid for — twice.
        In a savepoint, and never able to fail the conversion."""
        # The conversion's own pending writes flush first, so a failure there is
        # the conversion's to raise, never logged away as a research warning.
        await self.session.flush()
        try:
            from src.services.research_service import ResearchService

            async with self.session.begin_nested():
                await ResearchService(self.session, self.actor).on_lead_converted(
                    lead, new_contact_id=new_contact_id
                )
        except Exception as exc:
            log.warning("research.on_lead_converted_failed", lead=str(lead.id), error=str(exc))

    async def _carry_documents_to_opportunity(
        self, *, lead: Lead, opp: Opportunity
    ) -> None:
        """Move the lead's documents onto the opportunity it converted into.

        A document uploaded on a lead is evidence FOR the deal (the signed RFI,
        the budget approval attached in the Promote flow). Conversion
        soft-deletes the lead (FR-L-11), so anything left behind becomes
        unreachable from the UI — the document would still exist but no surface
        would list it.

        RE-POINTED, never copied: one document, one owner (rule 12). The blob is
        untouched — only the (entity_type, entity_id) pointer moves — so
        storage, checksums and the audit trail all stay intact, and provenance
        is still readable via ``opportunity.originating_lead_id``.
        """
        rows = await self.session.execute(
            select(Document).where(
                Document.org_id == self.actor.org_id,
                Document.entity_type == DocumentEntityType.LEAD,
                Document.entity_id == lead.id,
                Document.is_deleted.is_(False),
            )
        )
        docs = list(rows.scalars())
        if not docs:
            return
        for d in docs:
            d.entity_type = DocumentEntityType.OPPORTUNITY
            d.entity_id = opp.id
        await self.session.flush()
        await self.write_audit(
            action="document.carried_to_opportunity",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "lead_id": str(lead.id),
                "count": len(docs),
                "document_ids": [str(d.id) for d in docs],
            },
        )

    async def change_stage(
        self, opportunity_id: uuid.UUID, *, new_stage: OppStage, reason: str | None = None
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        # RBAC: advancing/regressing a deal is a pipeline-write action —
        # Marketing / Pre-Sales / Delivery can view but not move deals.
        self.require_role(*PIPELINE_WRITE_ROLES)
        prior = opp.stage
        if prior == new_stage:
            return opp
        # RD §C.3 — adjacency matrix, closed-deal immutability, regression
        # reasons, and the two forward hygiene gates ($0 deals and dateless
        # deals don't advance). One validator, one place
        # (src/services/stage_transitions), so every caller that moves a stage
        # inherits both gates — there are five stage-change entry points in the
        # UI alone (kanban drag, deal header, edit drawer, grid inline edit).
        validate_stage_transition(
            current=prior,
            new=new_stage,
            close_outcome=opp.close_outcome,
            reason=reason,
            tcv_amount=opp.tcv_amount if opp.tcv_amount is not None else Decimal("0"),
            expected_close_date=opp.expected_close_date,
            check_close_date=True,
        )
        opp.stage = new_stage
        opp.stage_changed_at = datetime.now(UTC)
        # Leaving Closing invalidates the Closing-only sub-status
        # (Negotiation/BAFO) — a regressed deal must not wear a stale chip.
        if prior == OppStage.CLOSING and new_stage != OppStage.CLOSING:
            opp.sub_status = None
        await self.write_audit(
            action="opportunity.stage_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"from": prior.value, "to": new_stage.value, "reason": reason},
        )
        # FR-OD-01: on entry to Developing, auto-create the opportunity Teams
        # channel via Microsoft Graph. Iron Rule 8 — any failure trips the
        # circuit breaker and surfaces a banner via DegradedMode; the audit
        # log retains the intent and a Celery retry will pick it up on the
        # next pass (`tasks.retry_pending_teams_channels`).
        if prior != OppStage.DEVELOPING and new_stage == OppStage.DEVELOPING:
            await self._provision_teams_channel(opp)
            # V&R Closure #2 (FR-T-03) — also notify the paired pre-sales
            # person for this opportunity's service offering. The dispatcher
            # is enqueue-only; Celery picks the row up on the next sweep.
            await self._notify_paired_presales_on_developing(opp)
        await self._upsert_forecast(opp)
        # MISSION-004: stage changed → the Deal Coach reassesses (async,
        # event-driven; a dead broker never blocks the stage move).
        try:
            from src.jobs.tasks import reassess_deal

            reassess_deal.delay(str(self.org_id), str(opp.id), "stage_changed")
        except Exception as exc:
            log.warning("deal_coach.enqueue_failed", error=str(exc))
        return opp

    async def reopen_closed_lost(
        self, opportunity_id: uuid.UUID, *, reason: str
    ) -> Opportunity:
        """FR-OC-09 — re-open a closed-lost opportunity.

        Eligibility:
          - Opportunity must be closed_outcome = LOST (closed-won is terminal).
          - close_outcome_at must be within REOPEN_WINDOW_DAYS (default 90).
          - Caller must be sales_manager+ (sales_manager / exec / org_admin /
            super_admin). Reps cannot reopen their own losses without
            management override.

        Effect:
          - close_outcome cleared (None) and close_outcome_at cleared.
          - stage reset to CLOSING (the gate the deal was at when it lost).
          - stage_changed_at refreshed so aging restarts cleanly.
          - audit row captures prior_close_outcome + rationale.

        Idempotency: re-running on an already-open opp raises Conflict.
        """
        REOPEN_WINDOW_DAYS = 90
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        reason_clean = (reason or "").strip()
        if not reason_clean:
            raise Validation("Re-open reason is required.")
        opp = await self.get(opportunity_id)
        if opp.close_outcome is None:
            raise Conflict("Opportunity is already open; nothing to re-open.")
        if opp.close_outcome != CloseOutcome.LOST:
            # Won deals have their own governed correction (`revert_won`) —
            # this path is for losses only.
            raise Conflict(
                "Only closed-lost opportunities can be re-opened here. "
                "To correct a mis-booked win, use the governed revert-won "
                "path (manager+, reasoned, audited).",
            )
        if opp.close_outcome_at is None:
            # Defensive — shouldn't happen, but be honest about it.
            raise Conflict("Cannot determine when this opportunity was closed.")
        age = datetime.now(UTC) - opp.close_outcome_at
        if age > timedelta(days=REOPEN_WINDOW_DAYS):
            raise Conflict(
                f"Closed more than {REOPEN_WINDOW_DAYS} days ago — re-open window expired. "
                "Create a new opportunity instead.",
            )

        prior_outcome = opp.close_outcome
        prior_stage = opp.stage
        opp.close_outcome = None
        opp.close_outcome_at = None
        opp.stage = OppStage.CLOSING
        opp.stage_changed_at = datetime.now(UTC)
        await self.write_audit(
            action="opportunity.reopened",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "prior_close_outcome": prior_outcome.value,
                "prior_stage": prior_stage.value,
                "new_stage": OppStage.CLOSING.value,
                "reason": reason_clean,
                "days_since_close": age.days,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def revert_won(
        self, opportunity_id: uuid.UUID, *, reason: str
    ) -> Opportunity:
        """The governed Won-correction — mirror of `reopen_closed_lost`.

        A mis-booked win is a fact of real sales ops; without this verb the
        book stays permanently wrong (or gets fixed by DB surgery). Rules:

          - HARD revert is sales_manager+ (the same authority that books a
            hard win). A rep may revert their OWN provisional mark — the
            symmetry is deliberate: who could create it may correct it.
          - Contract-backed wins are IRREVERTIBLE from StaffMind; wins with
            recorded actuals are blocked (validate_revert_won — one law,
            one place).
          - Window mirrors re-open (REOPEN_WINDOW_DAYS).

        Cascade unwind (the inverse of close_won, audited):
          - outcome/timestamps/won-reason/notes cleared; stage → CLOSING;
          - probability/promise reset to NEUTRAL — a reverted deal must be
            re-called by its owner, never silently re-inflate weighted
            pipeline at 100%;
          - account de-activated ONLY if this win was its only basis;
          - the CS handoff is withdrawn; forecast row recomputed;
          - if the Delivery/PMO handoff had been pushed, the audit flags
            that a correction notice is owed downstream (we cannot un-send
            an external push — we can refuse to hide it).
        """
        REOPEN_WINDOW_DAYS = 90
        reason_clean = (reason or "").strip()
        opp = await self.get(opportunity_id)

        # Who may act — decided before is-it-revertible (same order as
        # close_won's role-then-evidence).
        is_provisional = opp.close_outcome == CloseOutcome.WON_PROVISIONAL
        if is_provisional and opp.owner_user_id == self.actor.user_id:
            pass  # a rep corrects their own verbal mark
        else:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")

        if not reason_clean:
            raise Validation("A reason is required to revert a won deal.")

        from src.models.revenue_actual import RevenueActual

        has_actuals = (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        validate_revert_won(
            close_outcome=opp.close_outcome,
            contract_backed=bool(
                opp.contract_id
                or opp.contract_number
                or opp.contract_status == "executed"
            ),
            has_actuals=has_actuals,
        )
        if opp.close_outcome_at is not None:
            age = datetime.now(UTC) - opp.close_outcome_at
            if age > timedelta(days=REOPEN_WINDOW_DAYS):
                raise Conflict(
                    f"Won more than {REOPEN_WINDOW_DAYS} days ago — the "
                    "correction window has expired. Escalate to revenue ops.",
                )

        prior_outcome = opp.close_outcome
        was_hard = prior_outcome == CloseOutcome.WON
        delivery_was_pushed = opp.handoff_pushed_at is not None

        opp.close_outcome = None
        opp.close_outcome_at = None
        opp.closed_won_reasons = []
        opp.closed_won_notes = None
        opp.stage = OppStage.CLOSING
        opp.stage_changed_at = datetime.now(UTC)
        # Neutral forecast state — the owner must re-call the deal.
        opp.probability_pct = 0
        opp.has_promise = False
        opp.handoff_pushed_at = None
        # The captured amount goes with the win. Leaving it would make a
        # reverted deal read as "won X" to anything that resolves through
        # `booked_amount`, and leaving a stale `won_amount_source` would claim
        # a contract stated a figure the deal no longer has.
        reverted_amount = opp.won_amount
        reverted_ccy = opp.won_currency
        clear_won_amount(opp)

        account_deactivated = False
        if was_hard:
            account_deactivated = await self._deactivate_account_on_revert(opp)
            await self._withdraw_cs_handoff_on_revert(opp)

        await self.write_audit(
            action="opportunity.won_reverted",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "prior_close_outcome": prior_outcome.value,
                "reason": reason_clean,
                "account_deactivated": account_deactivated,
                "cs_handoff_withdrawn": was_hard,
                # An external push cannot be un-sent — surface the debt.
                "delivery_correction_required": delivery_was_pushed,
                # What the revert removed from the book, so the correction is
                # reconstructable without reading the pre-image.
                "won_amount_cleared": (
                    str(reverted_amount) if reverted_amount is not None else None
                ),
                "won_currency_cleared": reverted_ccy,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def _deactivate_account_on_revert(self, opp: Opportunity) -> bool:
        """Inverse of `_activate_account_on_won` — flip ACTIVE_CUSTOMER back
        to PROSPECT only when NO other hard win justifies active status
        (deterministic; an account made active by migration or another win
        is never touched). Returns True when flipped. Audited."""
        from src.models.account import Account, AccountStatus

        account = (
            await self.session.execute(
                select(Account).where(
                    Account.id == opp.account_id, Account.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        if account is None or account.account_status != AccountStatus.ACTIVE_CUSTOMER:
            return False
        other_win = (
            await self.session.execute(
                select(Opportunity.id)
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.account_id == account.id)
                .where(Opportunity.id != opp.id)
                .where(Opportunity.close_outcome == CloseOutcome.WON)
                .where(Opportunity.is_deleted.is_(False))
                .limit(1)
            )
        ).scalar_one_or_none()
        if other_win is not None:
            return False
        account.account_status = AccountStatus.PROSPECT
        await self.session.flush()
        await self.write_audit(
            action="account.deactivated_on_won_revert",
            entity_type="accounts",
            entity_id=account.id,
            context={"opportunity_id": str(opp.id)},
        )
        return True

    async def _withdraw_cs_handoff_on_revert(self, opp: Opportunity) -> None:
        """Withdraw the sales→CS handoff created by the reverted win. The
        handoff is an internal coordination artifact (its ONLY reader is the
        Customer Workspace onboarding block) — leaving it would show
        onboarding for a deal that is no longer won. Audited; recreated
        automatically if the deal is won again."""
        from src.models.customer_success_handoff import CustomerSuccessHandoff

        handoff = (
            await self.session.execute(
                select(CustomerSuccessHandoff).where(
                    CustomerSuccessHandoff.opportunity_id == opp.id,
                    CustomerSuccessHandoff.org_id == self.org_id,
                )
            )
        ).scalars().first()
        if handoff is None:
            return
        await self.session.delete(handoff)
        await self.session.flush()
        await self.write_audit(
            action="cs_handoff.withdrawn_on_won_revert",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"cs_handoff_id": str(handoff.id)},
        )

    async def _notify_paired_presales_on_developing(self, opp: Opportunity) -> None:
        """V&R Closure #2 (FR-T-03 / AGT-02 / FR-N-*).

        On entry to Developing, the paired pre-sales for the opportunity's
        service offering is also notified (in-app). The owner notification
        is handled by the existing channel-creation path; this adds the
        pairing-driven recipient.
        """
        from src.models.agent_decision import NotificationChannel
        from src.services.notification_service import NotificationService
        from src.services.sales_pairing_service import SalesPairingService

        try:
            pairing_svc = SalesPairingService(self.session, self.actor)
            ps_user = await pairing_svc.resolve_presales_for_opp(opp)
            if ps_user is None:
                return
            notif_svc = NotificationService(self.session, self.actor)
            await notif_svc.enqueue(
                recipient_user_id=ps_user.id,
                channel=NotificationChannel.IN_APP,
                # Named by the DEAL, not by `short_id`. That value exists so
                # the AI agents can cite a real opportunity without inventing
                # one (see src/agents — "NEVER invent short_ids"); it is a
                # machine handle. Quoting it at a person leaves them holding
                # "OPP-4F0511" with nowhere in the product to look it up.
                title=f"Deal moved to Developing — {opp.name}",
                body=(
                    f"You are the paired pre-sales for this service offering. "
                    f"{opp.name} just entered Developing."
                ),
                linked_entity_type="opportunities",
                linked_entity_id=opp.id,
            )
        except Exception as exc:  # pragma: no cover — never block stage
            log.warning(
                "opportunity.presales_notify.failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def _provision_teams_channel(self, opp: Opportunity) -> None:
        from src.core.exceptions import DegradedMode
        from src.integrations import circuit_breaker
        from src.integrations import graph as graph_integ
        from src.models.agent_decision import TeamsChannel

        # Idempotency: skip if a row already exists.
        existing = (
            await self.session.execute(
                select(TeamsChannel)
                .where(TeamsChannel.org_id == self.org_id)
                .where(TeamsChannel.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return

        try:
            async with circuit_breaker.guarded(
                self.session,
                org_id=self.org_id,
                integration_name="microsoft_graph",
            ):
                channel = await graph_integ.create_opportunity_channel(
                    opportunity_short_id=opp.short_id
                )
            self.session.add(
                TeamsChannel(
                    org_id=self.org_id,
                    opportunity_id=opp.id,
                    teams_channel_id=channel.channel_id,
                    channel_name=channel.channel_name,
                    is_archived=False,
                )
            )
            await self.session.flush()
            await self.write_audit(
                action="opportunity.teams_channel_created",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "channel_id": channel.channel_id,
                    "channel_name": channel.channel_name,
                },
            )
        except DegradedMode as exc:
            # Record the intent for Celery retry; do NOT fail the stage move
            # — Iron Rule 8 says the integration outage must not block the
            # core business action.
            await self.write_audit(
                action="opportunity.teams_channel_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "channel_name_hint": f"opp-{opp.short_id.lower()}",
                    "reason": str(exc)[:300],
                },
            )
            log.warning(
                "opportunity.teams_channel.deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def set_sub_status(
        self, opportunity_id: uuid.UUID, sub_status: OppSubStatus | None
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        if opp.stage != OppStage.CLOSING:
            raise Conflict("Sub-status only applies to Closing stage.")
        opp.sub_status = sub_status
        await self.write_audit(
            action="opportunity.sub_status_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"sub_status": sub_status.value if sub_status else None},
        )
        return opp

    async def set_heat(self, opportunity_id: uuid.UUID, heat: OppHeat) -> Opportunity:
        opp = await self.get(opportunity_id)
        prior = opp.heat
        opp.heat = heat
        await self.write_audit(
            action="opportunity.heat_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior.value, "new": heat.value},
        )
        return opp

    async def set_probability(self, opportunity_id: uuid.UUID, pct: int) -> Opportunity:
        if not 0 <= pct <= 100:
            raise Validation("probability_pct must be 0..100")
        opp = await self.get(opportunity_id)
        prior = opp.probability_pct
        opp.probability_pct = pct
        await self.write_audit(
            action="opportunity.probability_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": pct},
        )
        await self._upsert_forecast(opp)
        return opp

    async def set_promise(self, opportunity_id: uuid.UUID, has_promise: bool) -> Opportunity:
        opp = await self.get(opportunity_id)
        prior = opp.has_promise
        opp.has_promise = has_promise
        await self.write_audit(
            action="opportunity.promise_set" if has_promise else "opportunity.promise_unset",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": has_promise},
        )
        await self._upsert_forecast(opp)
        return opp

    async def set_proposal_url(
        self,
        opportunity_id: uuid.UUID,
        *,
        url: str | None,
    ) -> Opportunity:
        """FR-OP-05 — set the proposal-artefact URL on an opportunity.

        Passing ``url=None`` clears the field. A non-None URL is validated
        with ``urllib.parse`` and rejected unless its scheme is
        ``http`` or ``https``. IR-4 enforced via ``self.get``.
        """
        opp = await self.get(opportunity_id)
        prior = opp.proposal_url
        if url is None:
            opp.proposal_url = None
        else:
            import urllib.parse

            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise Validation(
                    "proposal_url must be an absolute http(s) URL."
                )
            opp.proposal_url = url
        await self.write_audit(
            action="opportunity.proposal_url_set",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": opp.proposal_url},
        )
        return opp

    async def delete(self, opportunity_id: uuid.UUID) -> None:
        """Admin delete — soft-deletes an opportunity (is_deleted=True) so it
        drops out of every list/board/report. Restricted to org_admin /
        super_admin. IR-4 enforced via self.get.
        """
        self.require_role(*DELETE_ROLES)
        opp = await self.get(opportunity_id)
        opp.is_deleted = True
        opp.deleted_at = datetime.now(UTC)
        opp.deleted_by = self.actor.user_id
        # Drop the MATERIALISED forecast row too. Every forecast/attainment READ
        # already filters Opportunity.is_deleted, so the computed numbers correct
        # themselves — but sales_forecasts kept a stale per-opportunity row that
        # nothing cleared, which is precisely the drift
        # `forecast_drift_watchdog_all_orgs` exists to shout about. Deleting a deal
        # should not leave a forecast row behind claiming it is still worth money.
        await self._delete_forecast_rows(opp.id)
        await self.write_audit(
            action="opportunity.deleted",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"by_role": self.actor.role},
        )

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Opportunity], int]:
        """Soft-deleted opportunities this actor may see — the recycle-bin read.

        Iron Rule 4 applies exactly as in `list`: org, region and
        restricted-partner. Kept as its own query rather than a flag on `list`
        so a deleted row can never surface in a normal listing by accident.
        Role gating belongs to the caller (RecycleBinService).
        """
        from sqlalchemy import func

        items = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(True))
        )
        items = self.apply_region_scope(items, Opportunity.region_id)
        items = self.apply_ownership_scope(items, Opportunity.owner_user_id)
        items = await self.apply_restricted_partner_scope(items, Opportunity.id)
        total_stmt = (
            select(func.count(Opportunity.id))
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(True))
        )
        total_stmt = self.apply_region_scope(total_stmt, Opportunity.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Opportunity.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Opportunity.id)
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Opportunity.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_by_ids(
        self, ids: list[uuid.UUID], *, include_deleted: bool
    ) -> list[Opportunity]:
        """IR-4-scoped fetch of the given opportunity ids (out-of-scope ids
        silently dropped). include_deleted reaches soft-deleted rows."""
        stmt = select(Opportunity).where(Opportunity.org_id == self.org_id).where(Opportunity.id.in_(ids))
        if not include_deleted:
            stmt = stmt.where(Opportunity.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def bulk_soft_delete(self, ids: list[uuid.UUID]) -> int:
        """Admin soft-delete of many opportunities (recoverable). IR-4 scoped;
        audited per row. Returns the count actually flipped."""
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Opportunity, ids, label="opportunities")  # ISO-06
        now = datetime.now(UTC)
        n = 0
        for opp in await self._scoped_by_ids(ids, include_deleted=False):
            opp.is_deleted = True
            opp.deleted_at = now
            opp.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="opportunity.deleted", entity_type="opportunities", entity_id=opp.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        """Undo a bulk soft-delete of opportunities. Admin; IR-4 scoped."""
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Opportunity, ids, label="opportunities")  # ISO-06
        n = 0
        for opp in await self._scoped_by_ids(ids, include_deleted=True):
            if not opp.is_deleted:
                continue
            opp.is_deleted = False
            opp.deleted_at = None
            opp.deleted_by = None
            n += 1
            await self.write_audit(
                action="opportunity.restored", entity_type="opportunities", entity_id=opp.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def update_details(
        self,
        opportunity_id: uuid.UUID,
        *,
        name: str | None = None,
        tcv_amount: Decimal | None = None,
        tcv_currency: str | None = None,
        expected_close_date: date | None = None,
        notes: str | None = None,
        competitor_intel: str | None = None,
        region_id: uuid.UUID | None = None,
        primary_contact_id: uuid.UUID | None = None,
        service_offering_id: uuid.UUID | None = None,
        account_id: uuid.UUID | None = None,
        # Sentinel kwargs so callers can distinguish "field omitted from
        # payload" (don't touch) from "field set to None" (clear value).
        name_set: bool = False,
        tcv_amount_set: bool = False,
        tcv_currency_set: bool = False,
        expected_close_date_set: bool = False,
        notes_set: bool = False,
        competitor_intel_set: bool = False,
        region_id_set: bool = False,
        primary_contact_id_set: bool = False,
        service_offering_id_set: bool = False,
        account_id_set: bool = False,
        engagement_type: EngagementType | None = None,
        engagement_type_set: bool = False,
    ) -> Opportunity:
        """Slice E — partial update of core deal details.

        Only fields with their _set flag True are written. Empty body
        is a no-op. Audit row carries a diff of {prior, new} per field
        so the trail stays parseable. Forecast recompute triggers when
        TCV changes (mirrors set_probability's behaviour).
        """
        opp = await self.get(opportunity_id)
        # RBAC: editing a deal is a pipeline-write action; the owner-or-manager
        # lock below still applies on top of the role gate.
        self.require_role(*PIPELINE_WRITE_ROLES)
        # Owner-or-manager lock — TCV/close-date reprice the weighted
        # pipeline; leads and contacts already owner-lock their edits and
        # the revenue-bearing record was the one that didn't (any in-region
        # rep could edit any deal's TCV).
        if opp.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        # Closed records are immutable for audit — the SERVER refuses, not
        # just the grid hiding its pencil. Reopen is the governed path.
        if opp.close_outcome is not None:
            raise Conflict(
                "This deal is closed — closed records are immutable. "
                "Reopen it (governed) before editing details.",
            )
        changes: dict[str, dict[str, object]] = {}

        # RENAME, added 2026-10-28. The deal's name was write-once: absent from
        # this signature, the router payload and the schema, so a typo caught
        # after save could not be corrected anywhere (rule 11: no dead ends).
        #
        # No gate of its own, deliberately. The three checks above already
        # cover it — pipeline-write role, owner-or-manager+, and closed-record
        # immutability — and a rename touches no FK, so Iron Rule 4 is already
        # satisfied by the `self.get()` that opened this method.
        #
        # `and name` guards the empty string: a deal must keep a name, and the
        # schema's min_length only constrains what is SENT, not None.
        if name_set and name and opp.name != name:
            changes["name"] = {"prior": opp.name, "new": name}
            opp.name = name

        if tcv_amount_set and opp.tcv_amount != tcv_amount:
            changes["tcv_amount"] = {
                "prior": str(opp.tcv_amount) if opp.tcv_amount is not None else None,
                "new": str(tcv_amount) if tcv_amount is not None else None,
            }
            opp.tcv_amount = tcv_amount

        if tcv_currency_set and tcv_currency and opp.tcv_currency != tcv_currency:
            changes["tcv_currency"] = {"prior": opp.tcv_currency, "new": tcv_currency}
            opp.tcv_currency = tcv_currency

        if expected_close_date_set and opp.expected_close_date != expected_close_date:
            changes["expected_close_date"] = {
                "prior": opp.expected_close_date.isoformat() if opp.expected_close_date else None,
                "new": expected_close_date.isoformat() if expected_close_date else None,
            }
            opp.expected_close_date = expected_close_date

        if notes_set and opp.notes != notes:
            # Don't dump full prior/new text into the audit context —
            # could be long. Length-only summary keeps the audit row
            # bounded and still useful for "who edited notes when".
            changes["notes"] = {
                "prior_len": len(opp.notes) if opp.notes else 0,
                "new_len": len(notes) if notes else 0,
            }
            opp.notes = notes

        if competitor_intel_set and opp.competitor_intel != competitor_intel:
            # Length-only audit (same rationale as `notes` above).
            changes["competitor_intel"] = {
                "prior_len": len(opp.competitor_intel) if opp.competitor_intel else 0,
                "new_len": len(competitor_intel) if competitor_intel else 0,
            }
            opp.competitor_intel = competitor_intel

        if region_id_set and region_id is not None and opp.region_id != region_id:
            # Iron Rule 4 — region-scoped actors can't move a deal out
            # of their region. The service-level get() already enforced
            # the actor's access to the source row; here we forbid moving
            # to a region the actor doesn't own.
            if not self.region_allows(region_id):
                from src.core.exceptions import PermissionDenied
                raise PermissionDenied(
                    "Cannot move an opportunity to a region outside your scope.",
                )
            await self.assert_region_in_org(region_id)  # R-1
            changes["region_id"] = {
                "prior": str(opp.region_id),
                "new": str(region_id),
            }
            opp.region_id = region_id

        # ACCOUNT — the customer this deal belongs to. Correcting it was
        # previously impossible from anywhere: no endpoint carried the field,
        # so a deal filed against the wrong customer stayed wrong.
        #
        # It sits BEFORE the contact block on purpose: a contact belongs to an
        # account, so moving the account makes the old contact invalid, and a
        # contact sent in the SAME call must be validated against the new
        # account rather than the old one.
        #
        # Three things make this safe rather than a hole:
        #   * `assert_account_visible` — Iron Rule 4 (org + region + restricted
        #     partner). You cannot move a deal onto an account you can't see.
        #   * The closed-record refusal above already fired, so a WON deal
        #     cannot be moved — its revenue is already booked against the
        #     current account in the Book of Business.
        #   * A stale contact is CLEARED, never silently carried across, which
        #     would leave the deal pointing at a person at another company.
        if account_id_set and account_id is not None and opp.account_id != account_id:
            await self.assert_account_visible(account_id)
            changes["account_id"] = {
                "prior": str(opp.account_id),
                "new": str(account_id),
            }
            opp.account_id = account_id
            if opp.primary_contact_id is not None and not (
                primary_contact_id_set and primary_contact_id is not None
            ):
                changes["primary_contact_id"] = {
                    "prior": str(opp.primary_contact_id),
                    "new": None,
                    "reason": "contact belonged to the previous account",
                }
                opp.primary_contact_id = None

        if primary_contact_id_set and opp.primary_contact_id != primary_contact_id:
            if primary_contact_id is not None:
                # F-06 + account membership — the contact must be on THIS
                # deal's account, not just in-org.
                await self.assert_contact_on_account(
                    primary_contact_id, opp.account_id
                )
            changes["primary_contact_id"] = {
                "prior": str(opp.primary_contact_id) if opp.primary_contact_id else None,
                "new": str(primary_contact_id) if primary_contact_id else None,
            }
            opp.primary_contact_id = primary_contact_id

        if service_offering_id_set and service_offering_id is not None and opp.service_offering_id != service_offering_id:
            # F-06 — the referenced offering must belong to this org.
            from src.models.service_offering import ServiceOffering
            await self.assert_in_org(
                ServiceOffering, service_offering_id, label="Service offering"
            )
            changes["service_offering_id"] = {
                "prior": str(opp.service_offering_id),
                "new": str(service_offering_id),
            }
            opp.service_offering_id = service_offering_id

        if engagement_type_set and opp.engagement_type != engagement_type:
            changes["engagement_type"] = {
                "prior": opp.engagement_type.value if opp.engagement_type else None,
                "new": engagement_type.value if engagement_type else None,
            }
            opp.engagement_type = engagement_type

        if not changes:
            return opp  # no-op

        await self.write_audit(
            action="opportunity.details_updated",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"changes": changes},
        )
        # TCV change affects weighted-pipeline forecast.
        if "tcv_amount" in changes:
            await self._upsert_forecast(opp)
        return opp

    # ---- Goal tagging ----
    async def tag_goal(self, opportunity_id: uuid.UUID, goal_id: uuid.UUID) -> None:
        opp = await self.get(opportunity_id)
        # F-06: a cross-org goal_id would pollute the foreign org's goal
        # rollups (and its FK error masqueraded as "tag already exists").
        from src.models.goal import GoalAspiration

        await self.assert_in_org(GoalAspiration, goal_id, label="Goal")
        self.session.add(
            OpportunityGoalTag(
                org_id=self.org_id, opportunity_id=opp.id, goal_id=goal_id
            )
        )
        try:
            await self.session.flush()
        # Narrowed from a bare `except Exception` (Phase 12). That swallow
        # reported EVERY database error as "Goal tag already exists" — so once
        # `org_id` became NOT NULL, a missed key would have surfaced to the
        # user as a duplicate-tag message and to us as nothing at all. A
        # uniqueness collision is the only failure this call should translate;
        # anything else is a fault and must keep its own traceback.
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("Goal tag already exists.")
        await self.write_audit(
            action="opportunity.goal_tagged",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"goal_id": str(goal_id)},
        )

    async def untag_goal(self, opportunity_id: uuid.UUID, goal_id: uuid.UUID) -> None:
        opp = await self.get(opportunity_id)
        await self.session.execute(
            delete(OpportunityGoalTag)
            .where(OpportunityGoalTag.org_id == self.org_id)
            .where(OpportunityGoalTag.opportunity_id == opp.id)
            .where(OpportunityGoalTag.goal_id == goal_id)
        )
        await self.write_audit(
            action="opportunity.goal_untagged",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"goal_id": str(goal_id)},
        )

    # ---- Partners ----
    async def add_partner(
        self,
        opportunity_id: uuid.UUID,
        *,
        partner_name: str,
        partner_type: PartnerType,
    ) -> OpportunityPartner:
        opp = await self.get(opportunity_id)
        partner = OpportunityPartner(
            org_id=self.org_id,
            opportunity_id=opp.id,
            partner_name=partner_name,
            partner_type=partner_type,
        )
        self.session.add(partner)
        try:
            await self.session.flush()
        except Exception:
            await self.session.rollback()
            raise Conflict(f"Partner {partner_name} already attached.")
        await self.write_audit(
            action="opportunity.partner_added",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"partner": partner_name, "type": partner_type.value},
        )
        return partner

    async def list_partners(self, opportunity_id: uuid.UUID) -> list[OpportunityPartner]:
        """Slice F — list partners attached to an opportunity.

        IR-4 enforced via ``self.get`` (which is tenant-scoped). Rows
        are returned in stable insertion order so the UI list doesn't
        re-shuffle between renders.
        """
        opp = await self.get(opportunity_id)
        rows = (
            await self.session.execute(
                select(OpportunityPartner)
                .where(OpportunityPartner.opportunity_id == opp.id)
                .order_by(OpportunityPartner.created_at)
            )
        ).scalars().all()
        return list(rows)

    async def remove_partner(
        self, opportunity_id: uuid.UUID, partner_id: uuid.UUID
    ) -> None:
        """Slice F — detach a partner. 404 if the partner_id doesn't
        belong to this opp (or to this tenant)."""
        opp = await self.get(opportunity_id)
        partner = (
            await self.session.execute(
                select(OpportunityPartner)
                .where(OpportunityPartner.id == partner_id)
                .where(OpportunityPartner.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()
        if partner is None:
            raise NotFound("Partner not found on this opportunity.")
        await self.session.delete(partner)
        await self.write_audit(
            action="opportunity.partner_removed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"partner_id": str(partner_id), "name": partner.partner_name},
        )

    async def list_tagged_goals(self, opportunity_id: uuid.UUID) -> list[uuid.UUID]:
        """Slice F — return goal IDs tagged on this opportunity.

        Returns IDs (not full GoalAspiration rows) — the router then
        resolves the goals via the Goal service / model in one batch
        query so we don't hard-import the goal model here. Keeps the
        opportunity service free of cross-domain joins.
        """
        opp = await self.get(opportunity_id)
        rows = (
            await self.session.execute(
                select(OpportunityGoalTag.goal_id)
                .where(OpportunityGoalTag.org_id == self.org_id)
                .where(OpportunityGoalTag.opportunity_id == opp.id)
            )
        ).all()
        return [r[0] for r in rows]

    async def reassign(
        self, opportunity_id: uuid.UUID, new_owner_user_id: uuid.UUID
    ) -> Opportunity:
        """Change the deal's owner (mirrors LeadService.reassign — same
        gate, shared owner guard, same audit shape).

        A CLOSED deal keeps its owner (2026-08-25). Its owner is who earned that
        result: a won deal's owner carries the attainment credit and the Book of
        Business attribution, so reassigning it would move revenue credit
        between people after the fact. Provisional wins are included because the
        frontend already treats any `close_outcome` as closed (the adapter
        derives stage from it) and the two must not disagree; the route back for
        a mis-booked win is `revert_won`, then reassign. This also matches the
        bulk handoff path, which deliberately moves only OPEN opportunities.
        """
        from src.services.base import OPPORTUNITY_OWNER_ROLES

        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        opp = await self.get(opportunity_id)
        if opp.close_outcome is not None:
            raise Conflict(
                "This deal is closed, so it keeps its owner — the result is "
                "already credited to them. Re-open it first if the owner is "
                "genuinely wrong.",
                details={
                    "opportunity_id": str(opp.id),
                    "close_outcome": opp.close_outcome.value,
                },
            )
        await self.assert_assignable_owner(new_owner_user_id)
        await self.assert_owner_role_allowed(
            new_owner_user_id, OPPORTUNITY_OWNER_ROLES, label="an opportunity"
        )
        prior = opp.owner_user_id
        opp.owner_user_id = new_owner_user_id
        await self.write_audit(
            action="opportunity.owner_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": str(prior), "new": str(new_owner_user_id)},
        )
        return opp

    # ---- Close-Won (with provisional) ----
    async def close_won(
        self,
        opportunity_id: uuid.UUID,
        *,
        provisional: bool,
        reasons: list[str] | None = None,
        notes: str | None = None,
        system_authority: str | None = None,
        won_exception_reason: str | None = None,
        evidence_ref: str | None = None,
        won_amount: Decimal | None = None,
        won_currency: str | None = None,
        won_amount_source: str = SOURCE_REP_ENTRY,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        # RD §C.5 — outcome guards. Lost→Won is forbidden forever (F-02);
        # the only path back from Lost is the governed re-open.
        validate_close_won(close_outcome=opp.close_outcome, provisional=provisional)
        # MISSION-001 interim governance (F-02): a HARD close-won is a
        # revenue-recognition event and requires sales_manager+ ... EXCEPT
        # the CLM-driven auto-Won path (RD §C.5a / MVP-1): when a contract-
        # executed event drives the close, the EXECUTED CONTRACT is the
        # authority, so `system_authority` bypasses the human gate. Only the
        # apply_contract_executed engine handler passes it; every REST/agent
        # close leaves it None and keeps the manager gate.
        if not provisional and system_authority is None:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        # RD §C.2 — evidence gate: a HARD human win must be BACKED by proof —
        # an executed/synced contract or a governed won-exception naming an
        # evidence_ref. CLM-authority + provisional wins are exempt. Runs after
        # the role gate so who-can-act is decided before is-it-backed.
        validate_close_won_evidence(
            provisional=provisional,
            system_authority=system_authority,
            has_contract_ref=bool(opp.contract_id or opp.contract_number),
            won_exception_reason=won_exception_reason,
            evidence_ref=evidence_ref,
        )
        opp.stage = OppStage.CLOSING
        opp.close_outcome = (
            CloseOutcome.WON_PROVISIONAL if provisional else CloseOutcome.WON
        )
        opp.close_outcome_at = datetime.now(UTC)
        opp.probability_pct = 100
        opp.has_promise = True
        # RD §H — capture what was ACTUALLY won. `tcv_amount` is left alone on
        # purpose: it is the pursuit estimate the forecast was built on, and
        # overwriting it (as SisterCompanyService used to) makes "what did we
        # think" vs "what did we win" unanswerable forever. `None` is a no-op,
        # not a clear, so the ~20 won-revenue readers fall back through
        # `booked_amount()` and no existing number moves.
        amount_captured = set_won_amount(
            opp,
            amount=won_amount,
            currency=won_currency,
            source=won_amount_source,
        )
        # Persist the rep's win-reason capture (mirror of the closed_lost_*
        # audit trio). MULTI-VALUED since 2026-08-13: a deal is rarely won for
        # one reason. `None` means "not specified" and leaves the deal alone;
        # `[]` explicitly clears it — the two are different requests.
        if reasons is not None:
            opp.closed_won_reasons = _clean_won_reasons(reasons)
        if notes is not None:
            cleaned_notes = notes.strip()
            opp.closed_won_notes = cleaned_notes or None
        # RD §C.2 — capture the governed won-exception + its evidence on the
        # deal (human-readable) and in the audit (the governance record).
        if won_exception_reason and evidence_ref:
            stamp = f"[won-exception: {won_exception_reason}] evidence: {evidence_ref.strip()}"
            opp.closed_won_notes = (
                f"{opp.closed_won_notes}\n{stamp}" if opp.closed_won_notes else stamp
            )
        await self.write_audit(
            action="opportunity.closed_won_provisional" if provisional else "opportunity.closed_won_hard",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "provisional": provisional,
                "reasons": list(opp.closed_won_reasons or []),
                "notes": opp.closed_won_notes,
                "system_authority": system_authority,
                "won_exception_reason": won_exception_reason,
                "evidence_ref": evidence_ref.strip() if evidence_ref else None,
                # The booked figure belongs in the governance record, not only
                # on the row: "who booked what, and was it their number or a
                # contract's" is the question an audit of the book asks.
                "won_amount": str(opp.won_amount) if amount_captured else None,
                "won_currency": opp.won_currency if amount_captured else None,
                "won_amount_source": opp.won_amount_source if amount_captured else None,
                # Stated explicitly so a close with no captured amount is
                # visibly an ESTIMATE in the trail, rather than looking like a
                # captured figure that happened to equal the estimate.
                "amount_basis": (
                    "captured" if amount_captured else "tcv_estimate"
                ),
            },
        )
        await self._upsert_forecast(opp)
        # Phase 4 P4-BoB: push to Delivery PMO so their MIS knows the
        # revenue. Iron Rule 8: failures DegradedMode but do NOT block
        # the close-won mutation. Celery beat re-tries from audit_logs.
        try:
            from src.services.bob_snapshot_service import BobSnapshotService
            await BobSnapshotService(self.session, self.actor).push_closed_won(
                opportunity_id=opp.id,
            )
        except Exception as exc:  # — best-effort
            await self.write_audit(
                action="opportunity.closed_won_push_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.closed_won.push_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        # RA6-H1 / v3-extra: pull the signed SOW from Claim (FR-OC-03) and
        # push the structured hand-off bundle to Delivery PMO (FR-OC-08).
        # Iron Rule 8: a Claim or Delivery PMO outage must NOT block close-won.
        try:
            from src.services.sow_auto_fetch_service import SowAutoFetchService
            sow_result = await SowAutoFetchService(
                self.session, self.actor
            ).fetch_and_attach(opp.id)
            log.info(
                "opportunity.closed_won.sow_auto_fetch",
                opportunity_id=str(opp.id),
                attached=sow_result is not None,
            )
        except DegradedMode as exc:
            log.warning(
                "opportunity.closed_won.sow_auto_fetch_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        except Exception as exc:  # — best-effort
            log.warning(
                "opportunity.closed_won.sow_auto_fetch_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        try:
            from src.services.delivery_pmo_handoff_service import (
                DeliveryPmoHandoffService,
            )
            handoff_result = await DeliveryPmoHandoffService(
                self.session, self.actor
            ).push_handoff(opp.id)
            log.info(
                "opportunity.closed_won.delivery_pmo_handoff",
                opportunity_id=str(opp.id),
                status=handoff_result.get("status"),
            )
            if handoff_result.get("status") == "delivered":
                opp.handoff_pushed_at = datetime.now(UTC)
                await self.session.flush()
        except DegradedMode as exc:
            log.warning(
                "opportunity.closed_won.handoff_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        except Exception as exc:  # — best-effort
            log.warning(
                "opportunity.closed_won.handoff_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        # MVP-1 — a HARD win means a real customer. Two consequences that
        # provisional (verbal) wins must NOT trigger:
        #   (1) activate the account (PROSPECT → ACTIVE_CUSTOMER) — an
        #       internal, deterministic state transition, atomic with the win.
        #   (2) create the sales→Customer-Success handoff through the engine
        #       (best-effort; a handoff failure never unwinds the win).
        if not provisional:
            await self._activate_account_on_won(opp)
            await self._create_cs_handoff_on_won(opp)
        return opp

    async def _activate_account_on_won(self, opp: Opportunity) -> None:
        """PROSPECT → ACTIVE_CUSTOMER on hard win (MVP-1). Constitution:
        'StaffMind ... activates the account'. Idempotent; audited."""
        from src.models.account import Account, AccountStatus

        account = (
            await self.session.execute(
                select(Account).where(
                    Account.id == opp.account_id, Account.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        if account is None or account.account_status == AccountStatus.ACTIVE_CUSTOMER:
            return
        prior = account.account_status.value
        account.account_status = AccountStatus.ACTIVE_CUSTOMER
        await self.session.flush()
        await self.write_audit(
            action="account.activated_on_won",
            entity_type="accounts",
            entity_id=account.id,
            context={"prior_status": prior, "opportunity_id": str(opp.id)},
        )

    async def _create_cs_handoff_on_won(self, opp: Opportunity) -> None:
        """Fire the sales→CS handoff through the Action Execution Engine
        (MVP-1). Internal, auto — the win is already governed. Best-effort:
        a handoff failure must never unwind the win (IR-8)."""
        try:
            from src.services.action_engine import ActionEngine

            evidence = [f"opportunity:{opp.id}"]
            if opp.contract_id:
                evidence.append(f"contract:{opp.contract_id}")
            summary = (
                f"{opp.name} is now an active customer"
                + (f" (contract {opp.contract_number})" if opp.contract_number else "")
                + ". Sales→CS handoff: onboard and confirm success criteria."
            )
            await ActionEngine(self.session, self.actor).submit(
                intent_type="create_cs_handoff",
                subject_type="opportunities",
                subject_id=opp.id,
                payload={
                    "opportunity_id": str(opp.id),
                    "account_id": str(opp.account_id),
                    "summary": summary,
                },
                evidence_refs=evidence,
                actor_kind="agent",
                actor_agent_id="platform",
                trigger_ref=f"opportunity:{opp.id}:cs_handoff",
                rationale="Deal won and account activated — hand off to Customer Success.",
                on_behalf_of_user_id=opp.owner_user_id,
            )
        except Exception as exc:  # — CS handoff is best-effort
            await self.write_audit(
                action="opportunity.cs_handoff_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.closed_won.cs_handoff_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def close_lost(
        self,
        opportunity_id: uuid.UUID,
        *,
        reason: ClosedLostReason,
        competitor: str | None = None,
        notes: str | None = None,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        # RBAC: closing a deal (even Lost) is a pipeline-write action —
        # Marketing / Pre-Sales / Delivery cannot close deals they can see.
        self.require_role(*PIPELINE_WRITE_ROLES)
        if opp.close_outcome is not None:
            raise Conflict("Opportunity already closed.")
        if reason == ClosedLostReason.COMPETITION and not competitor:
            raise Validation("competitor field required when reason=competition.")
        opp.stage = OppStage.CLOSING
        opp.close_outcome = CloseOutcome.LOST
        opp.close_outcome_at = datetime.now(UTC)
        opp.closed_lost_reason = reason
        opp.closed_lost_competitor = competitor
        opp.closed_lost_notes = notes
        opp.probability_pct = 0
        opp.has_promise = False
        await self.write_audit(
            action="opportunity.closed_lost",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "reason": reason.value,
                "competitor": competitor,
                "notes_present": notes is not None,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def apply_down_size(
        self,
        opportunity_id: uuid.UUID,
        *,
        new_tcv: Decimal,
        currency: str,
        new_end_date: date | None,
        reason: str | None = None,
        supporting_email_ref: str | None = None,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        if opp.close_outcome not in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            raise Conflict("Down-size applies to closed-won opportunities only.")
        if opp.tcv_amount is None:
            raise Validation("Original TCV is unknown.")
        # Money law (rule 5): a down-size is expressed in the deal's OWN
        # currency — comparing/percentaging a EUR amount against a USD TCV
        # is raw cross-currency math, and FX conversion is not this
        # endpoint's job. Fail closed BEFORE any amount comparison.
        if (currency or "").upper() != (opp.tcv_currency or "").upper():
            raise Validation(
                f"Down-size must be stated in the deal's currency "
                f"({opp.tcv_currency}); got {currency!r}."
            )
        if new_tcv >= opp.tcv_amount:
            raise Validation("new_tcv must be less than current TCV for a down-size.")

        # M-3 closure: threshold is configurable per-org (NFR-11). The
        # reduction math is the SHARED fail-closed helper (revenue_guards,
        # F-05) — the same formula the GTM target-downsize gate uses; never
        # a second inline derivation (rule 12).
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import (
            downsize_reduction_pct,
            requires_exec_approval,
        )
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        threshold_pct = settings.down_size_approval_threshold
        delta_pct = downsize_reduction_pct(opp.tcv_amount, new_tcv)
        if requires_exec_approval(delta_pct, threshold_pct) and self.actor.role not in (
            "sales_manager", "exec", "org_admin", "super_admin",
        ):
            raise Conflict(
                f"Down-size > {threshold_pct:g}% requires sales_manager approval."
            )

        original_tcv = opp.tcv_amount
        down_size_event = DownSizeEvent(
            org_id=self.org_id,
            opportunity_id=opp.id,
            applied_at=datetime.now(UTC),
            applied_by_user_id=self.actor.user_id,
            original_tcv=original_tcv,
            new_tcv=new_tcv,
            currency=currency,
            original_end_date=opp.expected_close_date,
            new_end_date=new_end_date,
            reason=reason,
            supporting_email_ref=supporting_email_ref,
        )
        self.session.add(down_size_event)
        opp.tcv_amount = new_tcv
        opp.tcv_currency = currency
        if new_end_date:
            opp.expected_close_date = new_end_date
        await self.write_audit(
            action="opportunity.down_sized",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"delta_pct": delta_pct, "new_tcv": str(new_tcv), "reason": reason},
        )
        await self._upsert_forecast(opp)
        # Flush so the DownSizeEvent has a primary key before we
        # reference it in the Delivery payload.
        await self.session.flush()

        # FR-T-09 (V&R Table 9 row 9 Must): push delta-adjustment to
        # Delivery PMO so BoB + run-rate retrofit automatically.
        # Iron Rule 8: failures DegradedMode but do NOT block the
        # down-size mutation. Celery beat re-tries from audit_logs.
        try:
            from src.services.bob_snapshot_service import BobSnapshotService
            await BobSnapshotService(self.session, self.actor).push_closed_won_adjustment(
                opportunity_id=opp.id,
                down_size_event_id=down_size_event.id,
                original_tcv=original_tcv,
                new_tcv=new_tcv,
                currency=currency,
                new_end_date=new_end_date,
                reason=reason,
            )
        except Exception as exc:  # — best-effort
            await self.write_audit(
                action="opportunity.down_size_push_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.down_size.push_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        return opp

    # ---- Forecast upsert ----
    async def _delete_forecast_rows(self, opportunity_id: uuid.UUID) -> int:
        """Remove the materialised sales_forecasts row(s) for one opportunity.

        Counterpart to `_upsert_forecast`. Used when the opportunity leaves the
        book (soft-delete): the computed reads already exclude it, so leaving the
        row behind only creates the drift the nightly watchdog reports.
        """
        from sqlalchemy import delete as sa_delete

        res = await self.session.execute(
            sa_delete(SalesForecast)
            .where(SalesForecast.org_id == self.org_id)
            .where(SalesForecast.opportunity_id == opportunity_id)
        )
        return int(res.rowcount or 0)

    async def _upsert_forecast(self, opp: Opportunity) -> None:
        """Materialize the per-opportunity row in sales_forecasts.

        FR-T-05 formula:
            forecast_amount =
              tcv × probability/100   when has_promise AND not closed-lost
              tcv                     when closed-won (provisional or hard)
              0                       otherwise
        """
        existing = (
            await self.session.execute(
                select(SalesForecast)
                .where(SalesForecast.org_id == self.org_id)
                .where(SalesForecast.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()

        # A won deal forecasts its BOOKED amount in ITS OWN currency. Note the
        # branch order changed: the old code short-circuited on
        # `tcv_amount is None` FIRST, which would now zero out a win that
        # captured a final amount on a deal whose estimate was never filled in
        # — a real booking silently forecast at 0. LOST is still first, because
        # a lost deal forecasts nothing whatever its amounts say.
        forecast_currency = opp.tcv_currency
        if opp.close_outcome == CloseOutcome.LOST:
            forecast_amount = Decimal("0")
        elif opp.close_outcome in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            booked = booked_amount(opp)
            forecast_amount = booked.amount or Decimal("0")
            # Must travel with the amount: a deal pursued in USD that contracts
            # in EUR would otherwise store a EUR figure labelled USD, and every
            # FX conversion downstream would compound the error.
            forecast_currency = booked.currency
        elif opp.tcv_amount is None:
            forecast_amount = Decimal("0")
        elif opp.has_promise:
            from src.services import revenue_formulas as rf
            forecast_amount = rf.weighted_pipeline([(opp.tcv_amount, opp.probability_pct)])
        else:
            forecast_amount = Decimal("0")

        now = datetime.now(UTC)
        if existing is None:
            self.session.add(
                SalesForecast(
                    org_id=self.org_id,
                    opportunity_id=opp.id,
                    tcv_amount=opp.tcv_amount or Decimal("0"),
                    tcv_currency=opp.tcv_currency,
                    probability_pct=opp.probability_pct,
                    expected_close_date=opp.expected_close_date,
                    stage=opp.stage,
                    has_promise=opp.has_promise,
                    forecast_amount=forecast_amount,
                    forecast_currency=forecast_currency,
                    recomputed_at=now,
                )
            )
        else:
            existing.tcv_amount = opp.tcv_amount or Decimal("0")
            existing.tcv_currency = opp.tcv_currency
            existing.probability_pct = opp.probability_pct
            existing.expected_close_date = opp.expected_close_date
            existing.stage = opp.stage
            existing.has_promise = opp.has_promise
            existing.forecast_amount = forecast_amount
            existing.forecast_currency = forecast_currency
            existing.recomputed_at = now
        await self.session.flush()
