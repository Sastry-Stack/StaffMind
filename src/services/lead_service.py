"""Lead service — capture, MQL/SQL, convert. Iron Rule 4 enforced.

Spec: §05.03, §05.04, §04.4.
Phase 1 MQL is manual (per §05.04 phase callout). Phase 3 brings AGT-03.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import and_, func, or_, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.activity_transcript import Activity, ActivityType
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.services.aggregation import (
    DEFAULT_MAX_BUCKETS,
    Bucket,
    SummaryDimension,
    assemble_summary,
    resolve_bucket_labels,
)
from src.services.base import (
    DELETE_ROLES,
    LEAD_WRITE_ROLES,
    MQL_APPROVE_ROLES,
    SQL_APPROVE_AT_CREATE_ROLES,
    TenantScopedService,
    humanize_role,
)
from src.services.name_search import person_name_predicate

#: "The caller did not mention this field", as distinct from "the caller sent
#: null". Every optional argument on a PATCH defaults to None, which collapses
#: those two very different intentions into one value — so `primary_contact_id
#: =None` meant "leave it alone" and there was NO way to express "clear it".
#: Detaching a contact from a lead was therefore impossible: the picker sent
#: null, the service read it as "unchanged", and the field silently stayed put.
#: Only fields that can legitimately be CLEARED need this; the rest keep None.
_UNSET: Any = object()

COMPANY_DETAIL_FIELDS = (
    "company_website",
    "company_industry_type_id",
    "company_employee_count",
    "company_city",
    "company_country",
)
COMPANY_DETAILS_ON_ACCOUNT_LEAD = (
    "Company details belong to a lead for a new company; "
    "this lead is against an account."
)


def _audit_value(value: Any) -> Any:
    """JSON-safe form of a field value for an audit row."""
    return str(value) if isinstance(value, uuid.UUID) else value


def _as_list(v):
    """Normalize a single value or list into a list (for ``col.in_([...])``).
    A single value stays byte-equivalent to the old ``col == value`` path."""
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


#: Terminal lifecycle states. Conversion/disqualification SOFT-DELETES the lead
#: so it leaves active-work lists, but the record stays readable as history —
#: `list(include_terminal=True)` and `get(include_terminal=True)` must agree on
#: what "still viewable" means, so both read this one definition.
TERMINAL_STATUSES = (LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED)


def _build_lead_list_conditions(
    *, status, mql_status, sql_status, owner_user_id, source_channel,
    has_promise, q, date_from=None, date_to=None, value_min=None, value_max=None,
    subject_contains=None, account_contains=None, account_id=None,
    region_id=None, primary_contact_id=None, contact_contains=None,
):
    """Build the value-filter WHERE expressions for ``list()`` ONCE.

    Extracted from ``list()`` (unchanged in behaviour) so ``summarize()`` can
    filter IDENTICALLY — a breakdown and the list a user drills into from it
    must never be able to disagree about which leads they describe. Its
    opportunity twin is ``opportunity_service._build_list_conditions``, and it
    is separate from the VISIBILITY clause for the same reason it always was:
    ``include_terminal`` decides which rows exist for this caller, not which
    of them match.

    Each categorical may be a single value or a list (multi-value); a single
    value yields ``col.in_([one])`` ≡ the old ``== value``.
    """
    conds = []
    if status is not None:
        conds.append(Lead.status.in_(_as_list(status)))
    if mql_status is not None:
        conds.append(Lead.mql_status.in_(_as_list(mql_status)))
    if sql_status is not None:
        conds.append(Lead.sql_status.in_(_as_list(sql_status)))
    if owner_user_id is not None:
        conds.append(Lead.owner_user_id.in_(_as_list(owner_user_id)))
    if source_channel is not None:
        conds.append(Lead.source_channel.in_(_as_list(source_channel)))
    if primary_contact_id is not None:
        # The LINKED contact — the existing-account branch of rule 11. Travels
        # as IDS (never a name fragment), mirroring the Opportunities filter:
        # two people share a surname far more often than two companies share
        # a name.
        #
        # STATED PLAINLY because it is surprising: on today's data this
        # matches almost nothing. 87 of 89 leads carry a TYPED person and no
        # linked contact, because that is what the net-new-company branch and
        # the Dynamics import both produce. `contact_contains` below is the
        # filter that actually reaches those rows. Both exist because the two
        # branches are both legitimate, and a filter that served only one
        # would be the half-surface rule 11 forbids.
        conds.append(Lead.primary_contact_id.in_(_as_list(primary_contact_id)))
    if contact_contains and contact_contains.strip():
        # THE PERSON ON THIS LEAD, whichever shape they take — the same union
        # the Contact COLUMN renders, so the funnel narrows the column it sits
        # in rather than a hidden subset of it.
        from src.models.contact import Contact as _ContactCol

        like_person = f"%{contact_contains.strip()}%"
        typed = person_name_predicate(
            Lead.contact_first_name, Lead.contact_last_name, contact_contains
        )
        linked = person_name_predicate(
            _ContactCol.first_name, _ContactCol.last_name, contact_contains
        )
        conds.append(
            typed
            | Lead.contact_email.ilike(like_person)
            | select(_ContactCol.id)
            .where(_ContactCol.id == Lead.primary_contact_id)
            .where(linked | _ContactCol.email.ilike(like_person))
            .exists()
        )
    if region_id is not None:
        # A USER filter layered ON TOP of `apply_region_scope` (Iron Rule 4),
        # never a replacement for it: a region-scoped actor asking for a region
        # they cannot see gets an empty list, not that region's leads. Mirrors
        # Accounts rather than Opportunities — `Lead.region_id` is nullable, but
        # every creation path requires one (`LeadCreate.region_id`), so there is
        # no unassigned bucket to model. A lead that somehow carries no region
        # matches no region filter, which is the honest answer: it has none.
        conds.append(Lead.region_id.in_(_as_list(region_id)))
    if has_promise is not None:
        conds.append(Lead.has_promise.is_(has_promise))
    if q and q.strip():
        like = f"%{q.strip()}%"
        # The Leads search box offers "name, company, or source", and the
        # company half was missing: a lead was findable by subject and
        # channel only, so searching an account name returned nothing. Both
        # company shapes are covered because a lead is EITHER against an
        # existing account OR a typed net-new company (rule 11) — matching
        # one and not the other would find half the leads. The account match
        # is an EXISTS rather than a join so it cannot duplicate rows or
        # disturb the sort joins the caller builds.
        from src.models.account import Account as _AcctQ
        from src.models.contact import Contact as _ContactQ

        # THE PERSON, added 2026-12-09. The same audit that found the Contacts
        # full-name bug found this one, and it is worse: a lead could not be
        # found by its person's first name, last name, full name OR email —
        # all four returned zero, because none of the three captured-person
        # columns was searched at all. The comment above says matching one
        # company shape and not the other "would find half the leads"; the
        # same argument applies to the person, so BOTH shapes are covered:
        #   * the CAPTURED person a rep typed (net-new-company branch), and
        #   * the LINKED contact a rep picked (existing-account branch).
        # Rule 11: a lead is either one or the other, so searching only one
        # of them would be a surface that half-serves two paths.
        person = person_name_predicate(
            Lead.contact_first_name, Lead.contact_last_name, q
        )
        linked_person = person_name_predicate(
            _ContactQ.first_name, _ContactQ.last_name, q
        )
        conds.append(
            Lead.subject.ilike(like)
            | Lead.source_channel.ilike(like)
            | Lead.company_name.ilike(like)
            | person
            | Lead.contact_email.ilike(like)
            | select(_AcctQ.id)
            .where(_AcctQ.id == Lead.account_id)
            .where(_AcctQ.name.ilike(like))
            .exists()
            | select(_ContactQ.id)
            .where(_ContactQ.id == Lead.primary_contact_id)
            .where(linked_person | _ContactQ.email.ilike(like))
            .exists()
        )
    # created_at is an INSTANT — UTC-instant bounds from the user's local
    # day (raw timestamptz compare, not a UTC-day cast). See account_service.
    from src.services.timezone import parse_utc_bound

    _from = parse_utc_bound(date_from, end_of_day=False)
    _to = parse_utc_bound(date_to, end_of_day=True)
    if _from is not None:
        conds.append(Lead.created_at >= _from)
    if _to is not None:
        conds.append(Lead.created_at <= _to)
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
    if value_min is not None:
        conds.append(Lead.estimated_value >= value_min)
    if value_max is not None:
        conds.append(Lead.estimated_value <= value_max)
    # PER-COLUMN text filters (the header funnels). Narrow ONE column each,
    # unlike `q` above which spans subject + channel + company + account at
    # once. Twin of `opportunity_service`'s name_contains/account_contains.
    if subject_contains and subject_contains.strip():
        conds.append(Lead.subject.ilike(f"%{subject_contains.strip()}%"))
    # Specific accounts BY ID — the Account column's searchable multi-select.
    #
    # Only the EXISTING-ACCOUNT branch can match, by definition: a net-new
    # company lead carries a typed `company_name` and a NULL `account_id`, so
    # there is no id to be any of. That is correct rather than a gap - "is any
    # of these three companies we already hold" cannot describe a company we do
    # not hold yet - but it means this filter and `account_contains` answer
    # genuinely different questions, and neither replaces the other.
    if account_id is not None:
        conds.append(Lead.account_id.in_(_as_list(account_id)))
    if account_contains and account_contains.strip():
        from src.models.account import Account as _AcctCol

        # BOTH company shapes, for the reason the keyword branch records: a
        # lead is EITHER against an existing account OR a typed net-new
        # company (rule 11), and matching only one would quietly hide half of
        # them from a filter whose column shows both.
        like_acct = f"%{account_contains.strip()}%"
        conds.append(
            Lead.company_name.ilike(like_acct)
            | select(_AcctCol.id)
            .where(_AcctCol.id == Lead.account_id)
            .where(_AcctCol.name.ilike(like_acct))
            .exists()
        )
    return conds


def _lead_filter_signature() -> tuple[frozenset[str], dict[str, Any]]:
    """The filter vocabulary of ``list()``, READ OFF the builder above — the
    same derivation as ``opportunity_service._list_filter_signature``, so an
    unknown filter name is REFUSED rather than silently ignored."""
    import inspect

    params = inspect.signature(_build_lead_list_conditions).parameters
    names = frozenset(params)
    defaults = {
        n: (None if p.default is inspect.Parameter.empty else p.default)
        for n, p in params.items()
    }
    return names, defaults


LEAD_FILTER_NAMES, _LEAD_FILTER_DEFAULTS = _lead_filter_signature()


def _visibility_clause(*, include_terminal: bool, include_admin_removed: bool = False):
    """Which lead rows this caller may see.

    Default: live rows only. With ``include_terminal``, soft-deleted rows also
    count IF they carry a terminal status — a converted or disqualified lead is
    history, not a deletion. Soft-deletes with any other status (a real delete)
    stay hidden either way, because they have no terminal marker.

    ``include_admin_removed`` (2026-08-05) is a NARROW opt-in for the admin
    removal path itself: an already-removed row is invisible to every normal
    read (that is the point), but the remover must still be able to LOAD it to
    say "already removed" instead of the misleading "Lead not found" a
    double-click used to produce. Read/list callers never pass it.
    """
    if not include_terminal:
        return Lead.is_deleted.is_(False)
    terminal_history = [
        Lead.is_deleted.is_(True),
        Lead.status.in_(TERMINAL_STATUSES),
    ]
    if not include_admin_removed:
        # An admin cascade-removal takes the row out of the history view too.
        # Without this the "delete a converted lead" action would have nothing
        # to change: conversion already set is_deleted, and this clause is the
        # only reason such a row is still listed (0054).
        terminal_history.append(Lead.admin_removed_at.is_(None))
    return or_(
        Lead.is_deleted.is_(False),
        and_(*terminal_history),
    )


class LeadService(TenantScopedService):
    # Sort allowlist — a safe public key to a real column. Unknown keys fall
    # back to created_at, which is what keeps this free of any injection
    # surface. A ClassVar rather than a local so the ONE place that knows what
    # a lead may be sorted by is the code that sorts it: the agent query
    # surface reads this table instead of restating it.
    _SORT_COLUMNS: ClassVar[dict[str, Any]] = {
        "subject": Lead.subject,
        "created": Lead.created_at,
        "status": Lead.status,
        "value": Lead.estimated_value,
        "source": Lead.source_channel,
    }
    # Sort keys that need a JOIN because they order by another table's NAME —
    # a lead carries only the owner/account id, and sorting on a raw FK would
    # order by a random UUID while the grid displays names.
    _SORT_JOINS: ClassVar[tuple[str, ...]] = ("owner", "account")

    async def list(
        self,
        *,
        status: LeadStatus | list[LeadStatus] | None = None,
        mql_status: MqlStatus | list[MqlStatus] | None = None,
        sql_status: SqlStatus | list[SqlStatus] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        source_channel: str | list[str] | None = None,
        has_promise: bool | None = None,
        include_terminal: bool = False,
        q: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        date_from: str | None = None,
        date_to: str | None = None,
        #: Estimated-value window, INCLUSIVE [min, max] -- money, not a period,
        #: so both ends are inclusive (see the note at the filter below).
        value_min: Decimal | None = None,
        value_max: Decimal | None = None,
        #: Per-COLUMN text filters (the header funnels). Narrow one column each,
        #: unlike `q` which spans subject + channel + company + account.
        subject_contains: str | None = None,
        account_contains: str | None = None,
        #: Specific accounts, BY ID. Matches the existing-account branch only -
        #: see the note in `_build_lead_list_conditions`.
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: Specific regions, BY ID (multi-select). Narrows WITHIN the caller's
        #: existing region scope - see the note in the builder.
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: The LINKED contact, BY ID (multi-select) - the existing-account
        #: branch only. See the builder for why `contact_contains` exists
        #: beside it rather than instead of it.
        primary_contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: The person on the lead, LINKED or TYPED - the union the Contact
        #: column renders.
        contact_contains: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Lead], int]:
        # Iron Rule 4 — all three layers (tenancy + region + restricted-partner).
        # Restricted-partner overlay applies via Lead.account_id when set; leads
        # without an account_id are not visible to restricted partners.
        #
        # `include_terminal` (Pipeline-counts fix): converted leads are
        # soft-deleted by OpportunityService.convert_lead so they don't
        # clutter active-work lists. But the Leads page pipeline counts
        # need them visible. When include_terminal=True, the is_deleted
        # filter is widened to also include rows whose `status` is one
        # of the terminal lifecycle states (converted / disqualified) —
        # close-without-conversion soft-deletes with arbitrary status
        # remain hidden because they have no terminal marker.
        is_visible = _visibility_clause(include_terminal=include_terminal)

        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                return [], 0
            stmt = stmt.where(Lead.account_id.in_(allow))
        # ALL value filters (categorical + keyword + date range) are built once
        # and applied to both the items and count queries so pagination totals
        # stay honest. Each categorical may be a single value or a list
        # (multi-value); a single value → `col.in_([one])` ≡ the old `== value`.
        conds = _build_lead_list_conditions(
            status=status, mql_status=mql_status, sql_status=sql_status,
            owner_user_id=owner_user_id, source_channel=source_channel,
            has_promise=has_promise, q=q, date_from=date_from, date_to=date_to,
            value_min=value_min, value_max=value_max,
            subject_contains=subject_contains, account_contains=account_contains,
            account_id=account_id, region_id=region_id,
            primary_contact_id=primary_contact_id,
            contact_contains=contact_contains,
        )
        for c in conds:
            stmt = stmt.where(c)

        # Sort allowlist (always includes a date). Unknown → created_at.
        # `source` is a direct column; `owner`/`account` sort by the joined
        # NAME (LEFT JOIN so leads without an owner/account still appear), which
        # is why they route through a join here rather than the simple map.
        from src.models.account import Account as _Acct
        from src.models.user import User as _User

        _sort_map = self._SORT_COLUMNS
        sort_key = (sort or "").strip().lower()
        asc = str(order).lower() == "asc"

        def _dir(*cols):  # apply asc/desc to each column expression
            return [c.asc() if asc else c.desc() for c in cols]

        # `Lead.id` last in every branch: rows sharing the sort value (a bulk
        # import's identical created_at) otherwise paginate
        # non-deterministically — same row twice, another row never.
        if sort_key == "owner":
            stmt = stmt.join(_User, Lead.owner_user_id == _User.id, isouter=True)
            stmt = stmt.order_by(*_dir(_User.last_name, _User.first_name), Lead.id)
        elif sort_key == "account":
            stmt = stmt.join(_Acct, Lead.account_id == _Acct.id, isouter=True)
            stmt = stmt.order_by(*_dir(_Acct.name), Lead.id)
        else:
            stmt = stmt.order_by(*_dir(_sort_map.get(sort_key, Lead.created_at)), Lead.id)
        stmt = stmt.limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()

        cnt = (
            select(func.count(Lead.id))
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        cnt = self.apply_region_scope(cnt, Lead.region_id)
        cnt = self.apply_ownership_scope(cnt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if allow:
                cnt = cnt.where(Lead.account_id.in_(allow))
        for c in conds:
            cnt = cnt.where(c)
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    #: What a lead summary may be grouped by. The twin of
    #: ``OpportunityService._SUMMARIZE_DIMENSIONS`` — same shape, same law: a
    #: dimension that is not here is REFUSED by name, never collapsed into one
    #: bucket and presented as the answer.
    _SUMMARIZE_DIMENSIONS: ClassVar[dict[str, SummaryDimension]] = {
        "status": SummaryDimension(
            expr=lambda: Lead.status, order=tuple(s.value for s in LeadStatus)
        ),
        "mql_status": SummaryDimension(expr=lambda: Lead.mql_status),
        "sql_status": SummaryDimension(expr=lambda: Lead.sql_status),
        "source_channel": SummaryDimension(
            expr=lambda: Lead.source_channel, null_label="(no source)"
        ),
        "owner": SummaryDimension(expr=lambda: Lead.owner_user_id, labels="user"),
        "account": SummaryDimension(
            expr=lambda: Lead.account_id,
            labels="account",
            cite_kind="account",
            # A net-new-company lead has NO account row (rule 11's exclusive
            # branch), so this bucket is real and common, not missing data.
            null_label="(net-new company)",
        ),
        "region": SummaryDimension(expr=lambda: Lead.region_id, labels="region"),
        "currency": SummaryDimension(expr=lambda: Lead.currency),
        "created_month": SummaryDimension(
            expr=lambda: func.date_trunc("month", Lead.created_at)
        ),
    }

    async def summarize(
        self,
        *,
        group_by: str = "status",
        include_terminal: bool = False,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
        **filters: Any,
    ) -> dict[str, Any]:
        """Group the SCOPED, FILTERED lead population — in the database.

        The sibling of ``list()``, sharing its filter builder and its whole
        Iron-Rule-4 scope, so a breakdown and the list behind it always
        describe the same leads. ``include_terminal`` carries across too: it
        decides which rows EXIST for this caller, so a summary that omitted it
        would count a different population than the page it came from.

        Estimated value is reported PER CURRENCY and never added across them.
        A lead may carry no currency at all (it inherits its region's default
        at convert time), and those land in their own bucket rather than being
        quietly folded into the org's main one.
        """
        dim = self._SUMMARIZE_DIMENSIONS.get(group_by)
        if dim is None:
            raise Validation(
                f"Leads cannot be grouped by {group_by!r}. Supported: "
                + ", ".join(sorted(self._SUMMARIZE_DIMENSIONS))
                + "."
            )
        unknown = sorted(set(filters) - LEAD_FILTER_NAMES)
        if unknown:
            raise Validation(
                f"Unknown lead filter(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(sorted(LEAD_FILTER_NAMES))}."
            )
        is_visible = _visibility_clause(include_terminal=include_terminal)
        conds = _build_lead_list_conditions(
            **{**_LEAD_FILTER_DEFAULTS, **filters}
        )
        key = dim.expr()
        stmt = (
            select(
                key.label("bucket_key"),
                Lead.currency,
                func.count(Lead.id),
                func.coalesce(func.sum(Lead.estimated_value), 0),
            )
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            # Same early return as `list()`: a restricted partner with no
            # allow-listed account sees nothing, and an empty IN() would be a
            # different (and wrong) statement.
            if not allow:
                return assemble_summary(
                    [], group_by=group_by, dimension=dim,
                    max_buckets=max_buckets, measure="estimated_value",
                    bucket_noun=f"{group_by} groups",
                )
            stmt = stmt.where(Lead.account_id.in_(allow))
        for c in conds:
            stmt = stmt.where(c)
        stmt = stmt.group_by(key, Lead.currency)

        buckets = [
            Bucket(key=k, currency=ccy, count=int(n or 0), value=Decimal(str(v or 0)))
            for k, ccy, n, v in (await self.session.execute(stmt)).all()
        ]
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
            measure="estimated_value",
            bucket_noun=f"{group_by} groups",
        )

    async def _assert_industry_exists(self, industry_type_id: uuid.UUID) -> None:
        from src.models.industry_type import IndustryType

        found = await self.session.scalar(
            select(IndustryType.id).where(IndustryType.id == industry_type_id)
        )
        if found is None:
            raise Validation("Industry not found.")

    async def _assert_subject_unique(
        self, subject: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """No two live leads in an org may carry the same name (2026-08-12, at
        the org's request — the list had two "TEst 1" rows and neither the
        create form nor the inline editor said a word).

        Case- and whitespace-insensitive: "TEst 1", "test 1" and " Test 1 "
        are the same name to a human reading the list, so they are the same
        name here. Comparing raw strings would let a duplicate through by a
        single capital and make the rule look broken.

        SOFT-DELETED LEADS DO RESERVE THEIR NAME (corrected 2026-08-12). The
        first cut excluded them, reasoning that a name blocked by a row nobody
        can see reads as a bug. That reasoning was wrong here, twice over:

          * A CONVERTED lead is soft-deleted by design and is still SHOWN in
            the Leads list — terminal rows stay visible so the full lifecycle
            lives in one place. Excluding them let a user rename a live lead
            onto a converted one and see two identical rows, which is exactly
            the duplicate this guard was asked to prevent.
          * Soft-delete is RECOVERABLE. A name freed while its lead sits in
            the recycle bin means restoring that lead resurrects a duplicate —
            a guard that can be defeated by waiting is not a guard.

        Only a PURGE frees a name, because only a purge removes the row.

        Scope is the ORG. Deliberately not per-account: the duplicate the org
        reported was two identically-named leads regardless of account, and a
        per-account rule would have allowed exactly that. If two accounts
        legitimately need the same subject, the name should say which customer
        it belongs to — which is the point.
        """
        cleaned = (subject or "").strip()
        if not cleaned:
            return  # length/blank rules belong to the schema, not this guard
        # Deliberately NOT filtered by is_deleted — see the docstring. The rows
        # this guard must consider are every lead still IN the table.
        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(func.lower(func.trim(Lead.subject)) == cleaned.lower())
        )
        if exclude_id is not None:
            stmt = stmt.where(Lead.id != exclude_id)
        clash = (await self.session.execute(stmt.limit(1))).scalar_one_or_none()
        if clash is not None:
            # Name WHICH lead holds the name. A converted or removed one is
            # still holding it, and "another lead is already called that" with
            # no such row on screen would send someone hunting.
            where = {
                LeadStatus.CONVERTED: " (already converted to an opportunity)",
                LeadStatus.DISQUALIFIED: " (disqualified)",
            }.get(clash.status, " (deleted)" if clash.is_deleted else "")
            raise Conflict(
                f"A lead named “{clash.subject}” already exists{where}. "
                "Please enter a different name.",
                details={
                    "field": "subject",
                    "conflicting_lead_id": str(clash.id),
                    "conflicting_subject": clash.subject,
                    "conflicting_status": clash.status.value,
                    "conflicting_is_deleted": bool(clash.is_deleted),
                },
            )

    async def _validate_source_channel(self, code: str) -> None:
        """Source channel must exist (and be active) in the org's lead_sources
        table. Replaces the old Postgres-enum guard: now that the column is
        varchar (migration 0020), we validate at the service layer so admins
        can add/disable codes via Settings → Lead Sources without code changes.
        """
        from src.models.lead_source import LeadSource
        row = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == code)
            )
        ).scalar_one_or_none()
        if row is None:
            raise Validation(
                f"Unknown source channel '{code}'. Add it in Settings → Lead Sources first.",
                details={"code": code},
            )
        if not row.is_active:
            raise Validation(
                f"Source channel '{code}' is disabled. Re-enable it in Settings → Lead Sources.",
                details={"code": code},
            )

    async def create(
        self,
        *,
        subject: str,
        # OPTIONAL since 0073. `None` means "no source on record" — the D365
        # export's Lead Source column is mostly empty, and the alternatives
        # were losing the lead or inventing a channel.
        #
        # This does NOT relax the create FORM, which has its own requirement:
        # a person creating a lead in the app knows where it came from, and
        # should say. It is the IMPORT that meets rows nobody recorded.
        source_channel: str | None = None,
        # NULLABLE since 0076, for IMPORTS ONLY: a net-new-company lead has no
        # account to inherit a territory from, and the org chose blank over the
        # old "default US" (2026-08-20) because a wrong region is invisible in
        # the data in a way an empty one is not. `LeadCreate` still requires
        # one — a person creating a lead in the app picks the territory.
        region_id: uuid.UUID | None,
        source_sub_channel: str | None = None,
        account_id: uuid.UUID | None = None,
        primary_contact_id: uuid.UUID | None = None,
        estimated_value: Decimal | None = None,
        currency: str | None = None,
        contact_first_name: str | None = None,
        contact_last_name: str | None = None,
        contact_email: str | None = None,
        contact_phone: str | None = None,
        contact_title: str | None = None,
        company_name: str | None = None,
        company_website: str | None = None,
        company_industry_type_id: uuid.UUID | None = None,
        company_employee_count: int | None = None,
        company_city: str | None = None,
        company_country: str | None = None,
        description: str | None = None,
        # Qualification captured ON THE CREATE FORM (2026-08-13 spec). Role-gated
        # below; a caller asking for something its role cannot decide is refused
        # rather than silently ignored, so the UI and the API agree.
        mql_approved: bool = False,
        mql_score: Decimal | None = None,
        sql_approved: bool = False,
    ) -> Lead:
        # RBAC (2026-07-16): sales roles + Marketing (lead-gen is theirs).
        # Pre-Sales / Delivery are read-only. (System inbound paths —
        # create_from_email / create_from_teams — run under system actors and
        # are intentionally NOT gated here.)
        self.require_role(*LEAD_WRITE_ROLES)
        # Iron Rule 4 write-side. A region-scoped actor cannot create outside
        # their own region — and a region-less lead (0076) is outside it, so
        # `None` is refused here by the same inequality rather than slipping
        # past it. Only the importer, which is never region-scoped, reaches the
        # blank case.
        if not self.region_allows(region_id):
            raise PermissionDenied(
                "Cannot create a lead outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        # ...and the TENANT layer, which the check above does not cover (R-1).
        # NULL passes: a region-less lead is legal (0076).
        await self.assert_region_in_org(region_id)
        await self._assert_subject_unique(subject)
        # Validated only when GIVEN. A source that is stated must still be
        # registered and active — only absence is legal, never an unvalidated
        # string.
        if source_channel is not None:
            await self._validate_source_channel(source_channel)
        company_details = {
            "company_website": company_website,
            "company_industry_type_id": company_industry_type_id,
            "company_employee_count": company_employee_count,
            "company_city": company_city,
            "company_country": company_country,
        }
        # Rule 11: company details belong to the new-company branch only.
        if account_id is not None and any(v is not None for v in company_details.values()):
            raise Validation(COMPANY_DETAILS_ON_ACCOUNT_LEAD)
        if company_industry_type_id is not None:
            await self._assert_industry_exists(company_industry_type_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        elif self.actor.is_restricted_partner:
            raise PermissionDenied(
                "Restricted-partner actors must create leads with an account_id "
                "within their allow-list.",
            )
        # A CONTACT WITHOUT AN ACCOUNT IS ALLOWED (org, 2026-09-09: "in leads,
        # if a lead has a primary contact also, allow it with a blank
        # account"). The refusal that used to live here read the whole-scenario
        # rule too strictly: the branch rule says a lead is EITHER against an
        # existing account OR a net-new company, and it does not follow that a
        # known person cannot be attached to the second kind.
        #
        # The real case is the Dynamics export: a lead with a Parent Contact
        # and no Parent Account, or one whose account has not been migrated
        # yet. Refusing it threw away the one thing that says who to call.
        #
        # WHAT IS STILL CHECKED, and what is not:
        #   * WITH an account — the contact must be ON that account. Unchanged,
        #     and it matters: a contact from a different company corrupts the
        #     buying committee and the send-recipient logic;
        #   * WITHOUT one — there is no account to check against, so the guard
        #     narrows to what can still be verified: the contact is IN THIS ORG
        #     and visible to this actor. Iron Rule 4 holds (cross-org is a
        #     404); what is not asserted is which company the person works
        #     for, because the lead does not claim one.
        if primary_contact_id is not None:
            if account_id is None:
                from src.models.contact import Contact

                await self.assert_in_org(
                    Contact, primary_contact_id, label="Primary contact",
                )
            else:
                await self.assert_contact_on_account(
                    primary_contact_id, account_id,
                )
        lead = Lead(
            org_id=self.org_id,
            subject=subject,
            source_channel=source_channel,
            source_sub_channel=source_sub_channel,
            account_id=account_id,
            primary_contact_id=primary_contact_id,
            owner_user_id=self.actor.user_id,
            region_id=region_id,
            estimated_value=estimated_value,
            currency=(currency.upper() if currency else None),
            contact_first_name=contact_first_name,
            contact_last_name=contact_last_name,
            contact_email=contact_email,
            contact_phone=contact_phone,
            contact_title=contact_title,
            company_name=company_name,
            **company_details,
            description=description,
        )
        self.session.add(lead)
        await self.session.flush()
        await self._apply_creation_qualification(
            lead,
            mql_approved=mql_approved,
            mql_score=mql_score,
            sql_approved=sql_approved,
        )
        await self.write_audit(
            action="lead.created",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "subject": subject,
                "channel": source_channel,
                "estimated_value": str(estimated_value) if estimated_value is not None else None,
                "currency": currency,
            },
        )
        return lead

    async def update(
        self,
        lead_id: uuid.UUID,
        *,
        subject: str | None = None,
        source_channel: str | None = None,
        source_sub_channel: str | None = None,
        account_id: uuid.UUID | None = None,
        region_id: uuid.UUID | None = None,
        #: `_UNSET` = untouched · a UUID = set it · None = CLEAR it.
        primary_contact_id: uuid.UUID | None = _UNSET,
        estimated_value: Decimal | None = None,
        currency: str | None = None,
        contact_first_name: str | None = None,
        contact_last_name: str | None = None,
        contact_email: str | None = None,
        contact_phone: str | None = None,
        contact_title: str | None = None,
        company_name: str | None = None,
        #: `_UNSET` = untouched · a value = set it · None = CLEAR it.
        company_website: str | None = _UNSET,
        company_industry_type_id: uuid.UUID | None = _UNSET,
        company_employee_count: int | None = _UNSET,
        company_city: str | None = _UNSET,
        company_country: str | None = _UNSET,
        description: str | None = None,
    ) -> Lead:
        """PATCH semantics — only fields explicitly provided are changed.

        Slice B of the Sales redesign. Owner-locked: only the lead owner
        can edit the lead — manager+ can override. Audit row captures
        each changed field and its prior value.

        Account changes are validated against the restricted-partner
        allow-list (Iron Rule 4 / FR-L-07).
        """
        lead = await self.get(lead_id)
        # RBAC: editing a lead is a write action (sales + Marketing); the
        # owner-vs-manager rule below still applies on top.
        self.require_role(*LEAD_WRITE_ROLES)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")

        company_details = {
            "company_website": company_website,
            "company_industry_type_id": company_industry_type_id,
            "company_employee_count": company_employee_count,
            "company_city": company_city,
            "company_country": company_country,
        }
        given_details = {k: v for k, v in company_details.items() if v is not _UNSET}
        # Rule 11: the lead's account AFTER this call (a new account_id wins).
        if (
            any(v is not None for v in given_details.values())
            and (account_id or lead.account_id) is not None
        ):
            raise Validation(COMPANY_DETAILS_ON_ACCOUNT_LEAD)
        if company_industry_type_id not in (None, _UNSET):
            await self._assert_industry_exists(company_industry_type_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        if source_channel is not None and source_channel != lead.source_channel:
            await self._validate_source_channel(source_channel)

        prior: dict[str, object | None] = {}
        changed: dict[str, object | None] = {}

        # Capture-audit 2026-07-10 — the typed person/company on a net-new
        # lead were UNFIXABLE after create (schema accepted them; nothing
        # passed them through): a typo'd email broke meeting auto-anchor
        # forever. Same PATCH semantics as every other field.
        person_fields = {
            "contact_first_name": contact_first_name,
            "contact_last_name": contact_last_name,
            "contact_email": contact_email,
            "contact_phone": contact_phone,
            "contact_title": contact_title,
            "company_name": company_name,
            "description": description,
        }
        for field, value in person_fields.items():
            if value is not None and value != getattr(lead, field):
                prior[field] = getattr(lead, field)
                changed[field] = value
                setattr(lead, field, value)
        # Company details: None CLEARS (the router sends only fields present).
        for field, value in given_details.items():
            if value != getattr(lead, field):
                prior[field] = _audit_value(getattr(lead, field))
                changed[field] = _audit_value(value)
                setattr(lead, field, value)

        if subject is not None and subject != lead.subject:
            # Same rule as create, and it has to live on BOTH paths: the grid's
            # inline editor and the edit drawer only ever PATCH, so a guard on
            # create alone would leave the exact case the org reported — a lead
            # RENAMED onto an existing name — wide open.
            await self._assert_subject_unique(subject, exclude_id=lead.id)
            prior["subject"] = lead.subject
            changed["subject"] = subject
            lead.subject = subject
        if source_channel is not None and source_channel != lead.source_channel:
            prior["source_channel"] = lead.source_channel
            changed["source_channel"] = source_channel
            lead.source_channel = source_channel
        if source_sub_channel is not None and source_sub_channel != lead.source_sub_channel:
            prior["source_sub_channel"] = lead.source_sub_channel
            changed["source_sub_channel"] = source_sub_channel
            lead.source_sub_channel = source_sub_channel
        # Region — fixable after create (a mis-regioned inbound/Teams lead was
        # previously unfixable and could fall outside the right team's scope).
        # Re-validate the region scope exactly like create.
        if region_id is not None and region_id != lead.region_id:
            if not self.region_allows(region_id):
                raise PermissionDenied(
                    "Cannot move a lead outside your region.",
                    details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                             "requested_region": str(region_id)},
                )
            await self.assert_region_in_org(region_id)  # R-1
            prior["region_id"] = str(lead.region_id)
            changed["region_id"] = str(region_id)
            lead.region_id = region_id
        if account_id is not None and account_id != lead.account_id:
            prior["account_id"] = str(lead.account_id) if lead.account_id else None
            changed["account_id"] = str(account_id)
            lead.account_id = account_id
            # Rule 14 exclusivity: a lead is EITHER an existing-account lead OR
            # a net-new company, never both. Create already enforces this
            # (`company_name=None if account_id else company`); update did not,
            # so a net-new lead later linked to its real account kept the typed
            # company and rendered two competing company chips. Clearing it
            # here is the same law applied on the same field, not a new rule.
            if lead.company_name:
                prior["company_name"] = lead.company_name
                changed["company_name"] = None
                lead.company_name = None
            # Same exclusivity for the company details typed with it.
            for field in COMPANY_DETAIL_FIELDS:
                if getattr(lead, field) is not None:
                    prior[field] = _audit_value(getattr(lead, field))
                    changed[field] = None
                    setattr(lead, field, None)
            # Account changed: a prior contact from the OLD account is now
            # stale — clear it unless this same call also sets a new one
            # (which is guarded against the new account below). Either an
            # omitted field or an explicit null leaves it to be cleared here.
            if lead.primary_contact_id is not None and (
                primary_contact_id is _UNSET or primary_contact_id is None
            ):
                prior["primary_contact_id"] = str(lead.primary_contact_id)
                changed["primary_contact_id"] = None
                lead.primary_contact_id = None
        # Explicit null = DETACH the contact. This is a real edit — a lead
        # captured against the wrong person has to be correctable without
        # picking a different wrong person — and it is only reachable because
        # the argument defaults to _UNSET rather than None.
        if primary_contact_id is None and lead.primary_contact_id is not None:
            prior["primary_contact_id"] = str(lead.primary_contact_id)
            changed["primary_contact_id"] = None
            lead.primary_contact_id = None
        if (
            primary_contact_id is not _UNSET
            and primary_contact_id is not None
            and primary_contact_id != lead.primary_contact_id
        ):
            # The contact must be on the lead's (possibly just-changed)
            # account; a no-account lead takes no contact picker at all.
            if lead.account_id is None:
                raise Validation(
                    "A primary contact can only be set on a lead against an "
                    "existing account.",
                )
            await self.assert_contact_on_account(
                primary_contact_id, lead.account_id
            )
            prior["primary_contact_id"] = (
                str(lead.primary_contact_id) if lead.primary_contact_id else None
            )
            changed["primary_contact_id"] = str(primary_contact_id)
            lead.primary_contact_id = primary_contact_id
        if estimated_value is not None and estimated_value != lead.estimated_value:
            prior["estimated_value"] = (
                str(lead.estimated_value) if lead.estimated_value is not None else None
            )
            changed["estimated_value"] = str(estimated_value)
            lead.estimated_value = estimated_value
        if currency is not None:
            norm = currency.upper()
            if norm != lead.currency:
                prior["currency"] = lead.currency
                changed["currency"] = norm
                lead.currency = norm

        if changed:
            await self.write_audit(
                action="lead.updated",
                entity_type="leads",
                entity_id=lead.id,
                context={"changed": changed, "prior": prior},
            )
        return lead

    async def get(
        self,
        lead_id: uuid.UUID,
        *,
        include_terminal: bool = False,
        include_admin_removed: bool = False,
    ) -> Lead:
        """Load one lead, Iron-Rule-4 scoped (404 on any out-of-scope miss).

        ``include_terminal`` mirrors ``list()``: the Leads page lists converted
        and disqualified leads so pipeline counts stay honest, so clicking one
        opens a detail page whose child panels then call this loader. Without
        the opt-in those panels 404 ("Lead not found") on a record the user is
        visibly looking at. READ callers pass True; write paths keep the strict
        default so nothing mutates a lead that has already converted.
        """
        # Iron Rule 4 — all three layers. Out-of-scope returns 404 (§05.18 AC).
        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(Lead.id == lead_id)
            .where(_visibility_clause(
                include_terminal=include_terminal,
                include_admin_removed=include_admin_removed,
            ))
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                raise NotFound("Lead not found.")
            stmt = stmt.where(Lead.account_id.in_(allow))
        lead = (await self.session.execute(stmt)).scalar_one_or_none()
        if lead is None:
            raise NotFound("Lead not found.")
        return lead

    async def _apply_creation_qualification(
        self,
        lead: Lead,
        *,
        mql_approved: bool,
        mql_score: Decimal | None,
        sql_approved: bool,
    ) -> None:
        """Apply the qualification the creator ticked on the CREATE form.

        Routes through the SAME `mql_approve` / `sql_approve` methods the
        post-creation buttons use — never a shortcut that writes the columns
        directly. That is what keeps one audit shape, one approver stamp and one
        set of gates for both paths (CLAUDE.md rule 12).

Nothing here writes the stage directly. What the stage does is decided by
        `_advance_to_qualified_if_gates_cleared`, which the approve methods call:

          * MQL ticked alone       → SQL still pending, so the lead stays at NEW.
          * SQL ticked alone       → MQL is recorded NOT_APPLICABLE below, which
                                     is NOT an approval, so the lead stays at NEW.
          * both ticked            → both APPROVED, so the lead is born QUALIFIED.

        Qualification and lifecycle remain two columns; the amended §5 (2026-08-13)
        just stops them disagreeing once no gate is left outstanding.

        Role is enforced, not assumed. A caller outside the permitted set is
        REFUSED rather than having its request quietly dropped: silently
        ignoring a tick would tell the user their lead was qualified when it
        was not.
        """
        role = self.actor.role

        if mql_approved:
            if role not in MQL_APPROVE_ROLES:
                raise PermissionDenied(
                    f"The {humanize_role(role)} role isn't permitted to approve "
                    "the MQL gate.",
                    details={"required_any_of": sorted(MQL_APPROVE_ROLES)},
                )
            await self.mql_approve(
                lead.id,
                score=float(mql_score) if mql_score is not None else None,
                rationale="Approved at lead creation",
            )
        elif mql_score is not None:
            # A score WITHOUT approval is legitimate (advisory), and it must not
            # imply a decision — `set_mql_score` is the honest home for it.
            await self.set_mql_score(lead.id, score=mql_score)

        if sql_approved:
            if role not in SQL_APPROVE_AT_CREATE_ROLES:
                raise PermissionDenied(
                    f"The {humanize_role(role)} role isn't permitted to approve "
                    "the SQL gate.",
                    details={"required_any_of": sorted(SQL_APPROVE_AT_CREATE_ROLES)},
                )
            # The MQL-before-SQL rule's own escape hatch: a Sales-side creator
            # is not waiting on Marketing, so the gate is recorded as NOT
            # APPLICABLE rather than left PENDING and bypassed. "Not applicable"
            # is a true statement about this lead; "pending" would not be.
            if lead.mql_status == MqlStatus.PENDING:
                lead.mql_status = MqlStatus.NOT_APPLICABLE
                await self.write_audit(
                    action="lead.mql_not_applicable",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={
                        "reason": "sales-created lead, SQL approved at creation",
                        "at_creation": True,
                    },
                )
            await self.sql_approve(
                lead.id,
                rationale="Approved at lead creation",
                at_creation=True,
            )

    async def _record_gate_activity(
        self, lead: Lead, *, subject: str, reason: str | None
    ) -> None:
        """Write a NOTE activity on the lead for an MQL/SQL gate decision.

        The audit_logs row remains the system-of-record (immutable trail);
        this Activity makes the decision + reason visible on the user-facing
        Activity Timeline so reps and managers can see *why* a lead was
        approved or rejected without needing audit-log access.
        """
        self.session.add(
            Activity(
                org_id=self.org_id,
                activity_type=ActivityType.NOTE,
                occurred_at=datetime.now(UTC),
                subject=subject,
                body=reason or None,
                lead_id=lead.id,
                # The gate decision's author — the whole point of surfacing these
                # on the timeline is accountability, which a nameless row cannot
                # provide.
                owner_user_id=self.actor.user_id,
                owner_role=self.actor.role,
                extracted_by_agent=False,
            )
        )

    async def mql_approve(
        self,
        lead_id: uuid.UUID,
        score: float | None = None,
        rationale: str | None = None,
    ) -> Lead:
        # Slice B.2 — `rationale` flows from the new MqlApproveRequest body
        # so the marketing lead's reasoning lands in audit_logs.context
        # (parity with sql_approve / sql_reject).
        self.require_role("marketing_lead", "sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        if lead.mql_status == MqlStatus.APPROVED:
            return lead
        lead.mql_status = MqlStatus.APPROVED
        lead.mql_score = score
        now = datetime.now(UTC)
        # `mql_scored_at` records when a SCORE was set; `mql_approved_at`
        # records when the GATE was decided. Separate columns because a score
        # can exist without an approval (set_mql_score / AGT-03 advisory).
        if score is not None:
            lead.mql_scored_at = now
        lead.mql_approved_at = now
        lead.mql_approved_by = self.actor.user_id
        ctx: dict[str, object] = {"score": score}
        if rationale:
            ctx["rationale"] = rationale
        await self.write_audit(
            action="lead.mql_approved",
            entity_type="leads",
            entity_id=lead.id,
            context=ctx,
        )
        # Surface the gate decision on the user-facing Activity Timeline.
        await self._record_gate_activity(
            lead, subject="MQL approved", reason=rationale,
        )
        # MQL on its own does not move the stage. This call only advances when
        # SQL is ALREADY approved — i.e. this approval cleared the last
        # outstanding gate, which happens whenever Sales qualified first.
        await self._advance_to_qualified_if_gates_cleared(lead)
        return lead

    async def mql_reject(self, lead_id: uuid.UUID, reason: str | None = None) -> Lead:
        self.require_role("marketing_lead", "sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        lead.mql_status = MqlStatus.REJECTED
        await self._close_on_gate_rejection(lead, gate="mql")
        await self.write_audit(
            action="lead.mql_rejected",
            entity_type="leads",
            entity_id=lead.id,
            context={"reason": reason},
        )
        await self._record_gate_activity(
            lead, subject="MQL rejected", reason=reason,
        )
        return lead

    async def set_mql_score(
        self, lead_id: uuid.UUID, *, score: Decimal, agent_recommended: bool = False,
    ) -> Lead:
        """Set/update the MQL score OUTSIDE the approve moment.

        The score was previously only writable inside `mql_approve`, so a
        rejected or never-approved lead was frozen at "Not scored" forever with
        no control to change it. This is human-governed and ADVISORY: it does
        NOT approve the MQL gate (approval stays a separate marketing_lead+
        decision). When `agent_recommended` is set — a human accepting the
        AGT-03 suggestion — and the gate is still pending, the status advances
        to AGENT_RECOMMENDED (advisory only, never APPROVED); a decided gate
        (approved/rejected) is left untouched.
        """
        self.require_role(*LEAD_WRITE_ROLES)
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            # `marketing_lead` belongs here because the MQL score is MARKETING's
            # artifact, not the seller's. `mql_approve` already lets a marketing
            # lead decide the gate on any lead with no owner check at all, so
            # omitting them here allowed the bigger decision (approve the gate)
            # while refusing the smaller one that feeds it (record the number) —
            # and it locked marketing out of "Use this score", the one action
            # AGT-03 exists to produce ("a recommended MQL action for marketing
            # review"). The seller's own judgements stay owner-locked WITHOUT
            # marketing: set_bant, sql_approve and set_promise are sales
            # qualification, and marketing does not speak for those.
            self.require_role(
                "marketing_lead", "sales_manager", "exec", "org_admin", "super_admin",
            )
        lead.mql_score = score
        lead.mql_scored_at = datetime.now(UTC)
        if agent_recommended and lead.mql_status == MqlStatus.PENDING:
            lead.mql_status = MqlStatus.AGENT_RECOMMENDED
        await self.write_audit(
            action="lead.mql_scored",
            entity_type="leads",
            entity_id=lead.id,
            context={"score": str(score), "agent_recommended": agent_recommended},
        )
        return lead

    # BANT items that must be confirmed for a clean SQL approval — a lead
    # cannot be declared Sales-Qualified while its Budget / Authority (decision
    # maker) / Need are admittedly unknown. Timeline + competition are advisory.
    # Keys mirror the frontend qualificationCriteria ids.
    _REQUIRED_BANT: ClassVar[tuple[str, ...]] = ("budget", "authority", "need")
    _BANT_LABEL: ClassVar[dict[str, str]] = {
        "budget": "Budget Confirmed",
        "authority": "Decision Maker Identified",
        "need": "Business Need Validated",
    }

    async def sql_approve(
        self,
        lead_id: uuid.UUID,
        rationale: str | None = None,
        *,
        bant_override: bool = False,
        at_creation: bool = False,
    ) -> Lead:
        # Owner-locked: only the lead owner can SQL (FR-L-07) — or manager+.
        # H-13 fix: do NOT set first_contact_at here; that field is owned by
        # ActivityService.record_activity_for_lead (set on the first logged
        # activity, per FR-L-10).
        # V&R FR-Q-03: rationale is recorded in the audit log when the
        # salesperson provides one (optional).
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        # A DISQUALIFIED lead must not silently requalify through the SQL
        # gate — that neutralized convert_lead's disqualified block (the
        # status was rewritten before convert checked it). RD's lifecycle
        # wants disqualified → recycled → re-opened; until recycle exists,
        # requalification is refused honestly.
        if lead.status == LeadStatus.DISQUALIFIED:
            raise Conflict(
                "This lead is disqualified. Re-open it first (manager+, with a "
                "reason) — re-qualifying is not something an SQL approval does "
                "quietly on the way past.",
                details={"code": "reopen_before_requalifying"},
            )

        # V&R §7.2 + §8.4 MQL → SQL ordering: a lead can only be sales-
        # qualified once it has marketing-qualified (or is explicitly
        # flagged not_applicable — the direct-opportunity / sister-company
        # path described in FR-L-12). Frontend already gates the SQL
        # button visually; this is the defensive backend guard against
        # direct API misuse + historical seed/test data drift.
        # `at_creation` is the ONLY exemption, and it is narrow: the creator is
        # the owner, the lead has just been born, and a Sales-side creator marks
        # MQL NOT_APPLICABLE on the same call — which is the escape hatch this
        # rule already grants. Post-creation SQL approval keeps the gate.
        if not at_creation and lead.mql_status not in (
            MqlStatus.APPROVED, MqlStatus.NOT_APPLICABLE
        ):
            raise Conflict(
                "Lead must be MQL-approved (or marked not-applicable) before SQL approval.",
                details={
                    "current_mql_status": lead.mql_status.value,
                    "required_mql_status_any_of": [
                        MqlStatus.APPROVED.value,
                        MqlStatus.NOT_APPLICABLE.value,
                    ],
                },
            )

        # Soft BANT gate (domain: SQL == sales-qualified, so the core BANT
        # must be established). Missing required items don't hard-block — a
        # manager may override with a justification, recorded as such. This
        # keeps qualified leads friction-free while making the "Required"
        # labels honest for the rest.
        bant = lead.bant_state or {}
        missing = [k for k in self._REQUIRED_BANT if not bant.get(k)]
        # A lead created seconds ago has an EMPTY checklist by definition, so
        # this gate would refuse every at-creation approval — not as a judgement
        # about the deal but as an artefact of ordering. Exempt there, recorded
        # in the audit as `at_creation`, and fully enforced on every later
        # approval, which is where BANT is actually knowable.
        if missing and not bant_override and not at_creation:
            raise Conflict(
                "Lead isn't fully qualified: "
                + ", ".join(self._BANT_LABEL[k] for k in missing)
                + " not confirmed. Confirm them, or approve with a reason (override).",
                details={
                    "code": "bant_incomplete",
                    "missing": missing,
                    "missing_labels": [self._BANT_LABEL[k] for k in missing],
                },
            )
        if missing and bant_override and not at_creation and not (
            rationale and rationale.strip()
        ):
            raise Validation(
                "Approving with unconfirmed qualification requires a reason.",
                details={"code": "bant_override_needs_reason", "missing": missing},
            )

        lead.sql_status = SqlStatus.APPROVED
        # The ATTRIBUTE and the STAGE stay separate fields, and the four readers
        # that once counted `status == QUALIFIED` still read `sql_status` — so
        # "Qualified" means qualified even on a lead whose stage has not caught
        # up. What changed on 2026-08-13 is narrow: SQL approval no longer writes
        # the stage BY ITSELF, but if it clears the last outstanding gate the
        # lead does advance to QUALIFIED (see
        # _advance_to_qualified_if_gates_cleared). SQL alone on an MQL-pending
        # lead still leaves the stage exactly where it was.
        lead.sql_approved_at = datetime.now(UTC)
        lead.sql_approved_by = self.actor.user_id
        override_ctx = (
            {"bant_override": True, "bant_missing": missing} if missing else {}
        )
        await self.write_audit(
            action="lead.sql_approved",
            entity_type="leads",
            entity_id=lead.id,
            context={
                **({"rationale": rationale} if rationale else {}),
                **override_ctx,
                **({"at_creation": True} if at_creation else {}),
                # The stage as it stood when the gate was decided. Any advance
                # is a SEPARATE audit row (lead.status_auto_advanced,
                # trigger=qualification_gates_cleared), so this stays a faithful
                # record of the approval itself rather than of its consequence.
                "lead_status_at_approval": lead.status.value,
            },
        )
        await self._record_gate_activity(
            lead, subject="SQL approved", reason=rationale,
        )
        await self._advance_to_qualified_if_gates_cleared(lead)
        return lead

    #: Stages the gates-cleared advance may move a lead OUT of. Anything else is
    #: left alone: QUALIFIED is already there, CONVERTED is past it, and
    #: DISQUALIFIED must never be requalified by a side effect (that is the
    #: governed recycle action `sql_approve` already refuses).
    _PRE_QUALIFIED_STAGES: frozenset[LeadStatus] = frozenset({
        LeadStatus.NEW,
        LeadStatus.ATTEMPTING_CONTACT,
        LeadStatus.ENGAGED,
    })

    async def apply_imported_qualification(
        self,
        lead: Lead,
        *,
        status: str | None = None,
        mql_status: str | None = None,
        sql_status: str | None = None,
        source_ref: str | None = None,
    ) -> None:
        """Set stage + gate decisions that arrived in an import file.

        Org decision 2026-08-20: a file exported from another StaffMind already
        carries these, and dropping them made every imported lead look brand new
        no matter how far it had actually got.

        HOW THE PROVENANCE PROBLEM IS ANSWERED. The columns were previously
        refused because "a gate decision needs an approver and a timestamp".
        That is still true, so both are written - the approver is the person who
        uploaded the file and the timestamp is the import. That is the honest
        reading: they are the one asserting, on the record, that this gate was
        cleared. Who approved it in the SOURCE system is not knowable from a
        spreadsheet, so it is not invented; the audit row says the decision came
        from a file, so a reader can always tell an imported gate from one
        somebody reviewed here. This mirrors the D365 migration, which sets
        historical `close_outcome` directly under migration authority rather
        than routing it through `close_won`.

        WHAT STILL DERIVES. The file does not get to contradict the gate rules:
        after the values land, the SAME two rules every other caller goes
        through run here too - both gates APPROVED advances the lead to
        Qualified, and a REJECTED gate closes it. So a file that approves both
        gates but leaves the stage at New produces a Qualified lead, and one
        that rejects a gate produces a closed one, exactly as if the decisions
        had been made in the app.
        """
        if not any((status, mql_status, sql_status)):
            return
        now = datetime.now(UTC)
        before = {
            "status": lead.status.value,
            "mql_status": lead.mql_status.value,
            "sql_status": lead.sql_status.value,
        }
        if status:
            lead.status = LeadStatus(status)
        if mql_status:
            lead.mql_status = MqlStatus(mql_status)
            if lead.mql_status == MqlStatus.APPROVED:
                lead.mql_approved_at = now
                lead.mql_approved_by = self.actor.user_id
        if sql_status:
            lead.sql_status = SqlStatus(sql_status)
            if lead.sql_status == SqlStatus.APPROVED:
                lead.sql_approved_at = now
                lead.sql_approved_by = self.actor.user_id
        await self.write_audit(
            action="lead.qualification_imported",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "before": before,
                "after": {
                    "status": lead.status.value,
                    "mql_status": lead.mql_status.value,
                    "sql_status": lead.sql_status.value,
                },
                # The approver on the record is the importer, NOT whoever
                # decided this in the system the file came from — which a
                # spreadsheet cannot tell us.
                "decided_in_source_system_by": "unknown",
                "source": source_ref or "bulk_import",
            },
        )
        # Same rules as every other path — never a second copy of them here.
        if lead.mql_status == MqlStatus.REJECTED:
            await self._close_on_gate_rejection(lead, gate="mql")
        elif lead.sql_status == SqlStatus.REJECTED:
            await self._close_on_gate_rejection(lead, gate="sql")
        else:
            await self._advance_to_qualified_if_gates_cleared(lead)

    async def _advance_to_qualified_if_gates_cleared(self, lead: Lead) -> None:
        """Move the lead to QUALIFIED once no qualification gate is outstanding.

        AMENDED 2026-08-13 at the org's explicit request, after the trade-off was
        put in writing and accepted. The §5 rule ("MQL/SQL approval must NOT
        change the Lead Stage") is NARROWED, not deleted: a SINGLE gate approval
        still never moves the stage — approve MQL alone and the lead stays where
        it is. Only the COMPOSITE condition advances it, because a lead that is
        both marketing- and sales-qualified sitting at "New" was reported as
        incoherent by the people using it, and they are right: the lifecycle's
        own step 4 is called Qualified.

BOTH gates must read APPROVED. Nothing else counts — REVISED 2026-08-13 (same
        day) after the first cut treated MQL NOT_APPLICABLE as "cleared" and the
        org ruled otherwise: only SQL approved leaves the lead at New, and a
        sales-created lead carries MQL NOT_APPLICABLE, so those stay put too.

        That is a deliberately narrow door. A lead reaches Qualified when two
        people have each said yes on the record — not when one said yes and the
        other gate was waived. NOT_APPLICABLE is a true statement about whether
        Marketing needs to look at the lead; it is not a marketing approval, and
        this rule refuses to read it as one. REJECTED likewise blocks.

        Forward-only and stage-guarded (see _PRE_QUALIFIED_STAGES). Idempotent:
        a lead already QUALIFIED is untouched, so re-approving writes no second
        row. Audited under the SAME action the activity-driven advance uses, with
        its own trigger, so one audit reader explains every automatic stage move.
        """
        if lead.sql_status != SqlStatus.APPROVED:
            return
        if lead.mql_status != MqlStatus.APPROVED:
            return
        if lead.status not in self._PRE_QUALIFIED_STAGES:
            return
        prior = lead.status
        lead.status = LeadStatus.QUALIFIED
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": LeadStatus.QUALIFIED.value,
                "trigger": "qualification_gates_cleared",
                "mql_status": lead.mql_status.value,
                "sql_status": lead.sql_status.value,
            },
        )

    async def _close_on_gate_rejection(self, lead: Lead, *, gate: str) -> None:
        """A rejected gate closes the lead (org rule, 2026-08-13).

        `sql_reject` already wrote DISQUALIFIED unconditionally; this is the same
        rule for MQL, in one place so the two gates cannot drift.

        A CONVERTED lead is exempt, which `sql_reject` previously was not: the
        opportunity already exists and its own governed close owns that outcome,
        so a late gate rejection must not reach back and disqualify the record it
        came from. Already-disqualified leads write no second row.
        """
        if lead.status in (LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED):
            return
        prior = lead.status
        lead.status = LeadStatus.DISQUALIFIED
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": LeadStatus.DISQUALIFIED.value,
                "trigger": "qualification_gate_rejected",
                "gate": gate,
            },
        )

    #: How long a disqualified lead stays re-openable. Mirrors
    #: `OpportunityService.reopen_closed_lost` so the two corrections age out
    #: alike. Past it the honest move is a fresh lead: the market moved, and
    #: re-animating a year-old record hides that.
    REOPEN_WINDOW_DAYS: ClassVar[int] = 90

    #: Audit actions that put a lead into DISQUALIFIED. Read to date the closure
    #: and to recover the stage held beforehand — there is no `disqualified_at`
    #: column, and the audit row is already the record.
    _DISQUALIFYING_ACTIONS: ClassVar[tuple[str, ...]] = (
        "lead.status_auto_advanced",       # a rejected gate
        "lead.closed_without_conversion",  # a human close
    )

    async def _last_disqualification(self, lead: Lead):
        """The newest audit row that disqualified this lead, or None."""
        from src.models.audit_log import AuditLog

        rows = (await self.session.execute(
            select(AuditLog)
            .where(
                AuditLog.org_id == self.actor.org_id,
                AuditLog.entity_type == "leads",
                AuditLog.entity_id == lead.id,
                AuditLog.action.in_(self._DISQUALIFYING_ACTIONS),
            )
            .order_by(AuditLog.created_at.desc())
            .limit(10)
        )).scalars().all()
        for row in rows:
            # `lead.status_auto_advanced` also carries the QUALIFIED advance, so
            # match on the outcome rather than on the action alone.
            if row.action == "lead.closed_without_conversion":
                return row
            if (row.context or {}).get("to") == LeadStatus.DISQUALIFIED.value:
                return row
        return None

    async def reopen_lead(self, lead_id: uuid.UUID, *, reason: str) -> Lead:
        """RD lifecycle `disqualified -> re-opened` — undo a closure.

        This is the path `sql_approve` has always pointed at and which did not
        exist: a rejected gate closes the lead, and until now nothing could walk
        that back, so one mistaken click ended a lead permanently.

        It is a CORRECTION, not RD's recycle. Recycle is a deliberate park with
        wake conditions (`recycle_conditions`: wake_at / wake_trigger, RD Lead
        entity) — "not now, raise it in six months". That is a separate capability
        and is NOT built here: conflating them would leave the park with no wake
        conditions and give the correction a name that lies about intent.

        Shaped on `OpportunityService.reopen_closed_lost` on purpose (rule 12 —
        one pattern for unwinding a governed decision): manager+, reason required,
        windowed, audited, and refused rather than silently no-op'd.

        Effect:
          * stage restored to the one the lead held before the closure, read from
            the audit row that closed it; NEW when no such row exists.
          * every REJECTED gate reset to PENDING. Leaving a rejection in place
            would put the lead back in play still carrying the refusal that
            removed it, and the next SQL approval would trip the ordering guard.
          * the close-without-conversion reason cleared, since it no longer holds.
        """
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        reason_clean = (reason or "").strip()
        if not reason_clean:
            raise Validation(
                "A reason is required to re-open a lead.",
                details={"code": "reopen_reason_required"},
            )
        # include_terminal: a DISQUALIFIED lead is exactly what this method
        # operates on, and `close_without_conversion` soft-deletes as well, so the
        # row must be LOADABLE rather than 404-ing on a lead the user is looking
        # at. include_admin_removed is on for the flag's own stated purpose — so an
        # already-removed row can be REFUSED BY NAME instead of reported missing.
        # Iron Rule 4 is untouched: org, region and partner scoping all still
        # apply, so an out-of-scope id still 404s. Mutating a CONVERTED lead is
        # prevented by the status guard immediately below, before any write.
        lead = await self.get(
            lead_id, include_terminal=True, include_admin_removed=True,
        )
        if lead.status != LeadStatus.DISQUALIFIED:
            raise Conflict(
                f"This lead is {lead.status.value}, not disqualified — there is "
                "nothing to re-open.",
                details={"current": lead.status.value},
            )
        # Only an ADMIN CASCADE removal is genuinely in the recycle bin, and the
        # marker is what says so. `list_deleted` treats a row as removable when
        # it is (is_deleted AND non-terminal) OR admin_removed_at is set — so a
        # DISQUALIFIED lead, being terminal, is in the bin only via that marker.
        #
        # CORRECTED: this branch previously refused every `is_deleted` lead and
        # told the user to "restore it from the recycle bin first". For a lead
        # closed via `close_without_conversion` that instruction was impossible to
        # follow — the closure sets is_deleted with a TERMINAL status, which
        # `list_deleted` deliberately excludes ("a disqualified lead is history,
        # not a deletion"), so the lead never appears in the bin. The advice sent
        # people to a screen that could not contain the record, and the lead was
        # unrecoverable. It is now re-opened here, soft-delete and all.
        if lead.admin_removed_at is not None:
            raise Conflict(
                "This lead was removed by an administrator. Restore it from the "
                "recycle bin first, then re-open it.",
                details={"code": "restore_from_recycle_bin_first"},
            )

        closure = await self._last_disqualification(lead)
        prior = None
        days_closed = None
        basis = "defaulted_no_audit_row"
        if closure is not None:
            age = datetime.now(UTC) - closure.created_at
            if age > timedelta(days=self.REOPEN_WINDOW_DAYS):
                raise Conflict(
                    f"Closed more than {self.REOPEN_WINDOW_DAYS} days ago — the "
                    "re-open window has expired. Create a new lead instead.",
                    details={"code": "reopen_window_expired", "days": age.days},
                )
            prior = (closure.context or {}).get("from")
            days_closed = age.days
            # A closure row can exist yet carry no prior stage: every
            # `lead.closed_without_conversion` row written before today does. That
            # is a different fact from "no closure row at all", and conflating the
            # two would report a missing audit trail where the trail exists and is
            # merely thin.
            basis = "audit_row" if prior else "defaulted_no_prior_stage_recorded"
        else:
            basis = "defaulted_no_audit_row"

        try:
            target = LeadStatus(prior) if prior else LeadStatus.NEW
        except ValueError:
            target = LeadStatus.NEW
        # Never restore INTO a terminal stage: the point is to put the lead back
        # in play, and a recorded `from` of converted/disqualified would defeat it.
        if target in (LeadStatus.DISQUALIFIED, LeadStatus.CONVERTED):
            target = LeadStatus.NEW

        gates_reset = []
        if lead.mql_status == MqlStatus.REJECTED:
            lead.mql_status = MqlStatus.PENDING
            lead.mql_approved_at = None
            lead.mql_approved_by = None
            gates_reset.append("mql")
        if lead.sql_status == SqlStatus.REJECTED:
            lead.sql_status = SqlStatus.PENDING
            lead.sql_approved_at = None
            lead.sql_approved_by = None
            gates_reset.append("sql")

        lead.status = target
        lead.close_without_conversion_reason = None
        # `close_without_conversion` sets is_deleted AND the status in ONE action,
        # so its inverse must clear both — undoing half of it would leave a lead
        # that reads as active while every list still filters it out. This is not
        # the recycle bin's job: the bin recovers records removed by the DELETE
        # action, which this lead was not (see the admin_removed_at guard above).
        soft_delete_lifted = lead.is_deleted
        if soft_delete_lifted:
            lead.is_deleted = False
            lead.deleted_at = None
            lead.deleted_by = None
        await self.write_audit(
            action="lead.reopened",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": LeadStatus.DISQUALIFIED.value,
                "to": target.value,
                "reason": reason_clean,
                "gates_reset": gates_reset,
                # Says whether the stage was RECOVERED or defaulted, so nobody
                # reads a fallback NEW as this lead's real history.
                "prior_stage_basis": basis,
                # Recorded because it is a second, separately consequential
                # effect: the row becomes visible to every list again.
                "soft_delete_lifted": soft_delete_lifted,
                **({"days_closed": days_closed} if days_closed is not None else {}),
            },
        )
        await self._record_gate_activity(
            lead, subject="Lead re-opened", reason=reason_clean,
        )
        return lead

    async def record_first_contact_if_needed(self, lead_id: uuid.UUID) -> None:
        """Called by ActivityService when an activity is recorded against a
        lead. Sets `first_contact_at` on the first such activity only
        (FR-L-10). Idempotent."""
        lead = await self.get(lead_id)
        if lead.first_contact_at is None:
            lead.first_contact_at = datetime.now(UTC)
            await self.write_audit(
                action="lead.first_contact_recorded",
                entity_type="leads",
                entity_id=lead.id,
            )

    # The forward-only LeadStatus pipeline used by manual_change_status and
    # auto_advance_status_on_activity. Terminal states (qualified / converted /
    # disqualified) are excluded — they only land via their dedicated flows
    # (the gates-cleared advance / convert_lead / sql_reject), which carry side
    # effects.
    _FORWARD_FLOW: tuple[LeadStatus, ...] = (
        LeadStatus.NEW,
        LeadStatus.ATTEMPTING_CONTACT,
        LeadStatus.ENGAGED,
    )

    async def auto_advance_status_on_activity(
        self,
        lead_id: uuid.UUID,
        *,
        activity_count: int,
    ) -> None:
        """V&R FR-L-10 companion — bump the lead through `new →
        attempting_contact → engaged` as activities accumulate.

        Rules (forward-only, never moves backward):
          • activity_count == 1 AND status == new          → attempting_contact
          • activity_count >= 3 AND status == attempting_contact → engaged

        No-op for terminal statuses (qualified / converted / disqualified)
        — those came from a deliberate workflow action and the activity
        path shouldn't override them. Audit row captures the transition.
        """
        lead = await self.get(lead_id)
        target: LeadStatus | None = None
        if activity_count == 1 and lead.status == LeadStatus.NEW:
            target = LeadStatus.ATTEMPTING_CONTACT
        elif activity_count >= 3 and lead.status == LeadStatus.ATTEMPTING_CONTACT:
            target = LeadStatus.ENGAGED
        if target is None:
            return
        prior = lead.status
        lead.status = target
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": target.value,
                "trigger": "activity_logged",
                "activity_count": activity_count,
            },
        )

    async def change_status(
        self,
        lead_id: uuid.UUID,
        *,
        new_status: LeadStatus,
        reason: str | None = None,
    ) -> Lead:
        """Manual status change — V&R Option C in the redesign.

        Available statuses through this endpoint: new / attempting_contact /
        engaged (the in-flight lifecycle). The terminal states (qualified /
        converted / disqualified) cannot be set here — callers must use the
        proper workflow endpoints (sql_approve, convert_lead, sql_reject)
        which carry additional side effects (mql_status update, opportunity
        creation, etc.).

        Role gate (amended 2026-08-06, at the org's request — a lead
        created by someone else, e.g. a manager routing inbound leads, must
        not sit stuck until it's formally reassigned before anyone can even
        make first contact):
          • ANY lead-write role (LEAD_WRITE_ROLES) may move a lead FORWARD
            within the in-flight pipeline — New → Contacted → Engaged —
            regardless of who owns it. This is deliberately the one
            exception to the owner-lock the rest of LeadService uses
            (update/sql_approve/set_bant/close_without_conversion all stay
            owner-or-manager+): forward contact/engagement is the lowest-
            stakes, earliest step and the one every rep must be able to take
            on any lead they can see, not just their own.
          • Backward moves (correcting an over-eager auto-bump) stay
            sales_manager+ only — that's a correction, not routine work.
        Audit row captures prior/new + reason.
        """
        if new_status not in self._FORWARD_FLOW:
            raise Validation(
                "This endpoint only accepts in-flight statuses (new, "
                "attempting_contact, engaged). Use /sql/approve to mark "
                "qualified, /convert to mark converted, /sql/reject to "
                "mark disqualified.",
                details={
                    "requested": new_status.value,
                    "allowed": [s.value for s in self._FORWARD_FLOW],
                },
            )

        lead = await self.get(lead_id)
        prior = lead.status
        if prior == new_status:
            return lead

        # Block backward moves from terminal states regardless of role —
        # those columns are owned by sql/convert flows and should never be
        # "rewound" through this endpoint.
        if prior not in self._FORWARD_FLOW:
            raise Conflict(
                f"Lead is in a terminal state ({prior.value}); cannot "
                f"change status through this endpoint.",
                details={"current": prior.value, "requested": new_status.value},
            )

        # Forward moves: any lead-write role, any owner. Backward moves
        # (corrections): manager+ only, same as every other override in
        # this service.
        prior_idx = self._FORWARD_FLOW.index(prior)
        new_idx = self._FORWARD_FLOW.index(new_status)
        is_backward = new_idx < prior_idx
        if is_backward:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        else:
            self.require_role(*LEAD_WRITE_ROLES)

        lead.status = new_status
        await self.write_audit(
            action="lead.status_changed",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": new_status.value,
                "direction": "backward" if is_backward else "forward",
                "reason": reason,
            },
        )
        return lead

    async def sql_reject(self, lead_id: uuid.UUID, reason: str | None = None) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        lead.sql_status = SqlStatus.REJECTED
        await self._close_on_gate_rejection(lead, gate="sql")
        await self.write_audit(
            action="lead.sql_rejected",
            entity_type="leads",
            entity_id=lead.id,
            context={"reason": reason},
        )
        await self._record_gate_activity(
            lead, subject="SQL rejected", reason=reason,
        )
        return lead

    async def set_bant(self, lead_id: uuid.UUID, changes: dict) -> Lead:
        """Merge advisory BANT checklist updates onto a lead.

        Owner-locked: only the lead owner can edit. Manager+ can override.
        Each toggle writes an audit row capturing the prior/new value per
        criterion, so sales-ops can see how qualification evolved.
        """
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        current = dict(lead.bant_state or {})
        prior_changed: dict[str, bool | None] = {}
        new_changed: dict[str, bool] = {}
        for key, value in changes.items():
            if value is None:
                continue
            if current.get(key) != value:
                prior_changed[key] = current.get(key)
                new_changed[key] = bool(value)
                current[key] = bool(value)
        if not new_changed:
            return lead
        lead.bant_state = current
        await self.write_audit(
            action="lead.bant_updated",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": prior_changed, "new": new_changed},
        )
        return lead

    async def set_promise(self, lead_id: uuid.UUID, has_promise: bool) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        prior = lead.has_promise
        lead.has_promise = has_promise
        await self.write_audit(
            action="lead.promise_set" if has_promise else "lead.promise_unset",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": prior, "new": has_promise},
        )
        return lead

    async def save_captured_contact(self, lead_id: uuid.UUID) -> Lead:
        """Materialize the lead's CAPTURED (typed) person as a real Contact on
        the lead's account and link it (primary_contact_id). The pre-convert
        counterpart of the convert-flow seeding (OpportunityService.convert_lead):
        a Contact requires an account, so this is only possible once the lead is
        linked to one — a net-new (typed-company) lead still materializes on
        convert. Owner-or-manager gated (mirrors update); IR-4 via get. Dedup /
        validation are ContactService's job — a dup email surfaces as Conflict.
        """
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        if lead.account_id is None:
            raise Validation(
                "Link the lead to an account first — a contact must belong to one. "
                "A net-new (typed-company) lead becomes a contact when you convert it."
            )
        if lead.primary_contact_id is not None:
            raise Validation("This lead is already linked to a contact.")
        if not (lead.contact_first_name and lead.contact_last_name and lead.contact_email):
            raise Validation(
                "Captured contact needs a first name, last name, and email to save."
            )
        from src.services.contact_service import ContactService
        contact = await ContactService(self.session, self.actor).create(
            account_id=lead.account_id,
            first_name=lead.contact_first_name,
            last_name=lead.contact_last_name,
            email=lead.contact_email,
            phone=lead.contact_phone,
            title=lead.contact_title,
        )
        lead.primary_contact_id = contact.id
        await self.write_audit(
            action="lead.captured_contact_saved",
            entity_type="leads",
            entity_id=lead.id,
            context={"contact_id": str(contact.id), "email": lead.contact_email},
        )
        return lead

    async def remove_converted(
        self, lead_id: uuid.UUID, *, scope: str = "lead_and_opportunity"
    ) -> dict[str, Any]:
        """Admin removal of a TERMINAL lead (converted — with its opportunity —
        or disqualified; 2026-08-04 the latter so an admin can delete ANY lead).

        The gap this closes: a converted lead cannot be deleted by the normal
        path. Conversion already set is_deleted, so `delete()` (which loads with
        the strict clause) returns "Lead not found", and the row is still on the
        Leads list because `_visibility_clause` shows terminal history. So the
        admin sees a row, is told it is "already removed", and can do nothing —
        which is not a coherent answer for junk or test data.

        What this does, and does not:
          * marks the lead admin_removed_at/_by, which takes it out of the
            terminal-history view (0054);
          * soft-deletes the OPPORTUNITY the lead became, delegating to
            OpportunityService.delete so that entity's own gate and audit run —
            no second implementation of "delete an opportunity";
          * does NOT touch the Account or Contact the conversion seeded. Those
            are customer records that outlive one lead and may carry other
            opportunities; cascading into them would destroy far more than the
            admin asked to remove. The caller is told so explicitly.
          * REFUSES where the opportunity's revenue is real, mirroring
            `validate_revert_won` exactly: an executed/CLM-backed contract is the
            authority, and recorded actuals cannot be silently un-booked.

        Everything is soft and audited, so the recycle bin can restore both rows.
        """
        self.require_role(*DELETE_ROLES)
        # The one write path that deliberately reaches a terminal lead: its whole
        # purpose is to act ON an already-terminal row. `include_admin_removed`
        # so a second attempt (double-click, stale tab) is told "already
        # removed" rather than the misleading "Lead not found" — before
        # 2026-08-05 the Conflict below was unreachable for exactly this reason.
        lead = await self.get(
            lead_id, include_terminal=True, include_admin_removed=True
        )
        if lead.admin_removed_at is not None:
            raise Conflict("This lead has already been removed.")

        # DISQUALIFIED (2026-08-04): an admin must be able to remove ANY lead —
        # a disqualified row previously had NO removal path (normal delete can't
        # see the already-soft-deleted row; this path refused non-converted), so
        # junk/test disqualifications sat on the list forever with a disabled
        # Delete. There is no opportunity to cascade into, so this is the
        # lead_only shape: mark admin_removed (leaves the terminal-history view,
        # enters the recycle bin, purgeable from there), audited.
        if lead.status is LeadStatus.DISQUALIFIED:
            lead.is_deleted = True
            lead.admin_removed_at = datetime.now(UTC)
            lead.admin_removed_by = self.actor.user_id
            await self.write_audit(
                action="lead.admin_removed",
                entity_type="leads",
                entity_id=lead.id,
                context={"by_role": self.actor.role, "scope": "lead_only",
                         "status": "disqualified"},
            )
            return {"lead_id": str(lead.id), "opportunity_id": None,
                    "opportunity_name": None, "scope": "lead_only"}

        if lead.status is not LeadStatus.CONVERTED or not lead.converted_opportunity_id:
            raise Validation(
                "This lead was not converted — use the normal delete instead.",
                details={"lead_id": str(lead_id), "status": str(lead.status)},
            )

        if scope not in ("lead_only", "lead_and_opportunity"):
            raise Validation(
                "scope must be 'lead_only' or 'lead_and_opportunity'.",
                details={"got": scope},
            )

        # LEAD ONLY: the admin keeps the deal. Nothing about the opportunity
        # changes, so none of the revenue guards apply — this is also the only
        # thing that CAN be done when the opportunity is already gone, which
        # previously left the whole action refused with nothing on offer.
        if scope == "lead_only":
            lead.admin_removed_at = datetime.now(UTC)
            lead.admin_removed_by = self.actor.user_id
            await self.write_audit(
                action="lead.admin_removed",
                entity_type="leads",
                entity_id=lead.id,
                context={"by_role": self.actor.role, "scope": "lead_only",
                         "opportunity_kept": str(lead.converted_opportunity_id)},
            )
            return {"lead_id": str(lead.id), "opportunity_id": None,
                    "opportunity_name": None, "scope": "lead_only"}

        from src.services.opportunity_service import OpportunityService

        opp_svc = OpportunityService(self.session, self.actor)
        # Iron Rule 4 comes free: a cross-region opportunity 404s here.
        opp = await opp_svc.get(lead.converted_opportunity_id)

        from src.models.revenue_actual import RevenueActual

        has_actuals = (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        contract_backed = bool(
            opp.contract_id or opp.contract_number or opp.contract_status == "executed"
        )
        if contract_backed:
            raise Conflict(
                "This lead's opportunity is backed by an executed contract synced "
                "from the CLM — the contract is the authority, so the deal cannot "
                "be removed from the StaffMind. Handle it in the CLM first.",
                details={"opportunity_id": str(opp.id)},
            )
        if has_actuals:
            raise Conflict(
                "Realized revenue (actuals) is recorded against this lead's "
                "opportunity — removing it would drop booked revenue out of the "
                "book. Resolve the actuals ledger first.",
                details={"opportunity_id": str(opp.id)},
            )

        opp_name = opp.name
        await opp_svc.delete(opp.id)

        lead.admin_removed_at = datetime.now(UTC)
        lead.admin_removed_by = self.actor.user_id
        await self.write_audit(
            action="lead.admin_removed",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "by_role": self.actor.role,
                "scope": "lead_and_opportunity",
                "cascaded_opportunity_id": str(opp.id),
                "cascaded_opportunity_name": opp_name,
                # The opportunity leaving the book is what removes it from
                # forecast and revenue attainment (both reads filter is_deleted),
                # and its materialised sales_forecasts row is deleted with it.
                "forecast_and_attainment": "recomputed without this deal",
            },
        )
        return {"lead_id": str(lead.id), "opportunity_id": str(opp.id),
                "opportunity_name": opp_name, "scope": "lead_and_opportunity"}

    async def preview_converted_removal(self, lead_id: uuid.UUID) -> dict[str, Any]:
        """What `remove_converted` WOULD remove, and what it would refuse.

        The confirm dialog must name the actual records — "this also deletes
        related records" is not something an admin can act on, and a cascade the
        user cannot see the shape of is one they cannot consent to. Read-only.
        """
        self.require_role(*DELETE_ROLES)
        lead = await self.get(lead_id, include_terminal=True)
        out: dict[str, Any] = {
            "lead_id": str(lead.id),
            "lead_subject": lead.subject,
            "opportunity": None,
            # Blocks the CASCADE only. Removing just the lead stays available
            # whatever the opportunity's state — including when it is already
            # gone, which used to leave the admin with nothing on offer.
            "blocked_reason": None,
            "lead_only_available": True,
            # What the cascade changes downstream, so the dialog can be specific
            # instead of hand-waving about "related records".
            "cascade_effects": [
                "The opportunity is removed from the pipeline",
                "Forecast and Revenue Attainment recompute without it",
                "Its materialised forecast row is deleted",
            ],
            # Stated so the admin knows the cascade's edge: these survive.
            "not_removed": ["Account", "Contact", "audit history"],
        }
        if lead.status is not LeadStatus.CONVERTED or not lead.converted_opportunity_id:
            out["blocked_reason"] = "This lead was not converted."
            return out

        from src.models.revenue_actual import RevenueActual
        from src.services.opportunity_service import OpportunityService

        try:
            opp = await OpportunityService(self.session, self.actor).get(
                lead.converted_opportunity_id
            )
        except NotFound:
            # Already gone (or out of scope) — the cascade has nothing to do.
            out["blocked_reason"] = (
                "The opportunity this lead became is no longer available."
            )
            return out

        out["opportunity"] = {
            "id": str(opp.id),
            "name": opp.name,
            "stage": str(getattr(opp.stage, "value", opp.stage)),
            "close_outcome": (
                str(getattr(opp.close_outcome, "value", opp.close_outcome))
                if opp.close_outcome
                else None
            ),
        }
        if opp.contract_id or opp.contract_number or opp.contract_status == "executed":
            out["blocked_reason"] = (
                "Its opportunity is backed by an executed contract (CLM is the "
                "authority)."
            )
        elif (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None:
            out["blocked_reason"] = (
                "Realized revenue (actuals) is recorded against its opportunity."
            )
        return out

    async def delete(self, lead_id: uuid.UUID) -> None:
        """Admin delete — soft-deletes a lead (is_deleted=True) so it drops
        out of every list/board. Restricted to org_admin / super_admin;
        unlike close_without_conversion (a business outcome any owner can
        record), this is an administrative removal. IR-4 via self.get.
        """
        self.require_role(*DELETE_ROLES)
        lead = await self.get(lead_id)
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        await self.write_audit(
            action="lead.deleted",
            entity_type="leads",
            entity_id=lead.id,
            context={"by_role": self.actor.role},
        )

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Lead], int]:
        """Administratively deleted leads this actor may see — the recycle-bin read.

        Iron Rule 4 applies exactly as in `list`: org, region and
        restricted-partner. Kept as its own query rather than a flag on `list`
        so a deleted row can never surface in a normal listing by accident.
        Role gating belongs to the caller (RecycleBinService).

        TERMINAL statuses are EXCLUDED, and that distinction is the whole point:
        `_visibility_predicate` above already states the law — "a converted or
        disqualified lead is history, not a deletion". Both convert_lead and
        close_without_conversion soft-delete the row as a side effect of a
        business outcome, so a naive is_deleted read shows them all (9 of them in
        the dev database) and invites an admin to "restore" a lead that already
        became an opportunity. Only a real delete — is_deleted with a
        non-terminal status — belongs in a recycle bin.
        """
        from sqlalchemy import func

        # Two kinds of administrative deletion belong in the bin, and the
        # difference is the whole point of the marker: an ordinary delete of a
        # LIVE lead (soft-deleted, non-terminal), and an admin CASCADE removal of
        # an already-converted one (0054). A lead soft-deleted merely by
        # converting or closing is history, not a deletion, and stays out.
        removable = or_(
            and_(Lead.is_deleted.is_(True), Lead.status.notin_(TERMINAL_STATUSES)),
            Lead.admin_removed_at.isnot(None),
        )
        items = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(removable)
        )
        items = self.apply_region_scope(items, Lead.region_id)
        items = self.apply_ownership_scope(items, Lead.owner_user_id)
        items = await self.apply_restricted_partner_scope(items, Lead.id)
        total_stmt = (
            select(func.count(Lead.id))
            .where(Lead.org_id == self.org_id)
            .where(removable)
        )
        total_stmt = self.apply_region_scope(total_stmt, Lead.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Lead.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Lead.id)
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Lead.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_by_ids(
        self, ids: list[uuid.UUID], *, include_deleted: bool
    ) -> list[Lead]:
        """IR-4-scoped fetch of the given lead ids (out-of-scope ids silently
        dropped). include_deleted reaches soft-deleted rows for restore."""
        stmt = select(Lead).where(Lead.org_id == self.org_id).where(Lead.id.in_(ids))
        if not include_deleted:
            stmt = stmt.where(Lead.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            # Empty allow-list → in_([]) matches no rows (safe, no leak).
            stmt = stmt.where(Lead.account_id.in_(allow or []))
        return list((await self.session.execute(stmt)).scalars().all())

    async def bulk_soft_delete(self, ids: list[uuid.UUID]) -> int:
        """Admin soft-delete of many leads (recoverable). IR-4 scoped;
        audited per row. Returns the count actually flipped."""
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Lead, ids, label="leads")  # ISO-06
        now = datetime.now(UTC)
        n = 0
        for lead in await self._scoped_by_ids(ids, include_deleted=False):
            lead.is_deleted = True
            lead.deleted_at = now
            lead.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="lead.deleted", entity_type="leads", entity_id=lead.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        """Undo a soft-delete of leads. Admin; IR-4 scoped.

        An ADMIN-REMOVED converted lead restores differently, and getting this
        wrong produces a corrupt row: clearing is_deleted on a converted lead
        would put it back in ACTIVE work lists, competing with the very
        opportunity it became. Such a lead returns to what it was before the
        removal — soft-deleted, visible as terminal history — by clearing only
        the admin_removed marker (0054). The cascaded opportunity is restored
        separately through its own service, which is what the recycle bin does.
        """
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Lead, ids, label="leads")  # ISO-06
        n = 0
        for lead in await self._scoped_by_ids(ids, include_deleted=True):
            if lead.admin_removed_at is not None:
                lead.admin_removed_at = None
                lead.admin_removed_by = None
                if lead.status not in TERMINAL_STATUSES:
                    # A non-terminal admin removal was an ordinary delete too.
                    lead.is_deleted = False
                    lead.deleted_at = None
                    lead.deleted_by = None
                n += 1
                await self.write_audit(
                    action="lead.restored", entity_type="leads", entity_id=lead.id,
                    context={"by_role": self.actor.role, "admin_removal_undone": True},
                )
                continue
            if not lead.is_deleted:
                continue
            lead.is_deleted = False
            lead.deleted_at = None
            lead.deleted_by = None
            n += 1
            await self.write_audit(
                action="lead.restored", entity_type="leads", entity_id=lead.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def close_without_conversion(
        self, lead_id: uuid.UUID, reason: str
    ) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        prior_status = lead.status
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        lead.close_without_conversion_reason = reason
        # Closing without conversion IS a disqualification. Setting status
        # also makes the lead visible under the Leads → Disqualified deck via
        # the include_terminal filter (which keys on TERMINAL statuses);
        # without this, the soft-deleted row was invisible to every list.
        lead.status = LeadStatus.DISQUALIFIED
        await self.write_audit(
            action="lead.closed_without_conversion",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "reason": reason,
                # `from`/`to` match every other stage-changing audit row. This one
                # recorded only the reason, so the stage the lead was closed OUT of
                # was nowhere on the record — which meant `reopen_lead` could not
                # put it back and had to default to New. Rows written before this
                # still cannot be restored precisely, and reopen says so rather
                # than implying it recovered a stage it guessed.
                "from": prior_status.value,
                "to": LeadStatus.DISQUALIFIED.value,
                "soft_deleted": True,
            },
        )
        # Surface on the user-facing Activity Timeline alongside the audit row.
        await self._record_gate_activity(
            lead, subject="Lead closed without conversion", reason=reason,
        )
        return lead

    async def create_from_email(
        self,
        *,
        sender_address: str,
        sender_name: str | None,
        subject: str,
        body_text: str,
        region_id: uuid.UUID,
        source_channel: str = "inbound_marketing",
        received_at: datetime | None = None,
        message_id: str | None = None,
        default_owner_user_id: uuid.UUID,
    ) -> Lead:
        """FR-L-03 email-inbound capture. Idempotent on RFC-822 Message-ID.

        Behaviour:
          1. If a lead with the same `message_id` already exists in this
             org, return it (idempotency for retried webhook deliveries).
          2. Attempt to resolve the sender's account by email domain. If a
             match exists, attach `account_id`; otherwise leave NULL — the
             marketing/sales rep can enrich later.
          3. Build a Lead with source_channel=INBOUND_MARKETING + body
             snippet appended.

        Iron Rule 4: every read filters self.org_id. This service is invoked
        from the email-inbound router with an `ActorContext` whose role is
        `delivery_pmo_system` style system actor (leadership scope) so the
        inbound gateway is not bound to any region.
        """
        from sqlalchemy import func

        from src.models.account import Account
        from src.models.audit_log import AuditLog

        # Source-channel discipline for the inbound door: find-or-create
        # (the webhook lead-capture precedent) — a REAL lead must never
        # bounce off catalog config, but it must land under a registered,
        # reportable channel rather than an unvalidated string.
        from src.models.lead_source import LeadSource

        known = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == source_channel)
            )
        ).scalar_one_or_none()
        if known is None:
            self.session.add(LeadSource(
                org_id=self.org_id,
                code=source_channel,
                label=source_channel.replace("_", " ").title(),
            ))
            await self.session.flush()

        # 1. Idempotency on Message-ID via the audit log (we don't add a
        #    dedicated column to leads to avoid a fresh migration in Phase 1).
        if message_id:
            prior = (await self.session.execute(
                select(AuditLog.entity_id)
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.action == "lead.created_from_email")
                .where(AuditLog.context["message_id"].astext == message_id)
                .limit(1)
            )).scalar_one_or_none()
            if prior is not None:
                existing = (await self.session.execute(
                    select(Lead).where(Lead.id == prior)
                )).scalar_one_or_none()
                if existing is not None:
                    return existing

        # 2. Resolve account by email domain (case-insensitive match).
        account_id: uuid.UUID | None = None
        domain = sender_address.split("@", 1)[1].lower() if "@" in sender_address else None
        if domain:
            account_id = (await self.session.execute(
                select(Account.id)
                .where(Account.org_id == self.org_id)
                .where(func.lower(Account.domain) == domain)
                .where(Account.is_deleted.is_(False))
                .limit(1)
            )).scalar_one_or_none()

        # 3. Build subject / body snippet
        full_subject = subject if subject else "(email lead, no subject)"
        snippet = body_text.strip()[:1000] if body_text else ""

        # The other half of C-10's door — see create_from_teams. R-1.
        await self.assert_region_in_org(region_id)

        lead = Lead(
            org_id=self.org_id,
            subject=full_subject,
            source_channel=source_channel,
            source_sub_channel=f"email:{sender_address}",
            account_id=account_id,
            owner_user_id=default_owner_user_id,
            region_id=region_id,
        )
        self.session.add(lead)
        await self.session.flush()
        await self.write_audit(
            action="lead.created_from_email",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "sender": sender_address,
                "subject": full_subject[:200],
                "message_id": message_id,
                "snippet_len": len(snippet),
                "matched_account": str(account_id) if account_id else None,
            },
        )
        return lead

    async def create_from_teams(
        self,
        *,
        subject: str,
        teams_user_id: str,
        teams_channel_id: str | None,
        notes: str | None,
        region_id: uuid.UUID,
        default_owner_user_id: uuid.UUID,
        source_channel: str = "salesperson_contacts",
        account_id: uuid.UUID | None = None,
        capture_duration_ms: int | None = None,
    ) -> Lead:
        """V&R §3.2 SC #3 — Teams-bot capture path.

        Persists a lead row from a Teams adaptive-card confirmation, with
        timing populated by the caller (the router measures elapsed ms
        from request start). Enrichment (account match, MQL score) runs
        asynchronously via the existing AGT-03 pipeline; this method
        only writes the minimal row needed for the 30s SLA.

        Iron Rule 4: org_id stamped from `self.actor.org_id`; region must
        match the actor's region for region-scoped roles (system actors
        bypass via leadership-class).
        """
        if not self.region_allows(region_id):
            raise PermissionDenied(
                "Cannot create a Teams-captured lead outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        # F-06 — the webhook body's account_id is untrusted input; never
        # write a foreign-org FK.
        if account_id is not None:
            from src.models.account import Account as _Account

            await self.assert_in_org(_Account, account_id, label="Account")

        # C-10's own door. The router resolves this region with an org
        # predicate now, so this is the backstop rather than the fix — but
        # this is the exact path the finding named, and a guard here costs one
        # indexed lookup on a webhook.
        await self.assert_region_in_org(region_id)  # R-1

        lead = Lead(
            org_id=self.org_id,
            subject=subject if subject else f"(teams lead from {teams_user_id})",
            source_channel=source_channel,
            source_sub_channel=f"teams:{teams_user_id}",
            account_id=account_id,
            owner_user_id=default_owner_user_id,
            region_id=region_id,
            capture_duration_ms=capture_duration_ms,
        )
        self.session.add(lead)
        await self.session.flush()
        await self.write_audit(
            action="lead.created_from_teams",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "teams_user_id": teams_user_id,
                "teams_channel_id": teams_channel_id,
                "capture_duration_ms": capture_duration_ms,
                "notes_len": len(notes or ""),
            },
        )
        return lead

    async def reassign(self, lead_id: uuid.UUID, new_owner_user_id: uuid.UUID) -> Lead:
        """Hand the lead to a different owner. Manager+ (FR-L-07 owner-lock:
        no owner exception — not even the current owner reassigns themselves).

        A CONVERTED or DISQUALIFIED lead keeps its owner (2026-08-25): both are
        closed history. A converted lead's live continuation is the opportunity
        it became, which has its own owner and its own reassignment; rewriting
        who is recorded against the closed lead changes the record of who did
        the work without moving any work. Mirrors the opportunity rule and the
        grid, which already refuses inline edits on a terminal lead.
        """
        from src.services.base import LEAD_OWNER_ROLES

        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        if lead.status in TERMINAL_STATUSES:
            # Each terminal state gets its own next step, because they are
            # genuinely different: a converted lead HAS a live continuation to
            # reassign instead, a disqualified one has to be re-opened first.
            remedy = (
                "Reassign the opportunity it became instead."
                if lead.status is LeadStatus.CONVERTED
                else "Re-open it first if the owner is genuinely wrong."
            )
            raise Conflict(
                f"This lead is {lead.status.value}, so it keeps its owner — it "
                f"is closed history. {remedy}",
                details={"lead_id": str(lead.id), "status": lead.status.value},
            )
        await self.assert_assignable_owner(new_owner_user_id)
        await self.assert_owner_role_allowed(
            new_owner_user_id, LEAD_OWNER_ROLES, label="a lead"
        )
        prior = lead.owner_user_id
        lead.owner_user_id = new_owner_user_id
        await self.write_audit(
            action="lead.owner_changed",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": str(prior), "new": str(new_owner_user_id)},
        )
        return lead
