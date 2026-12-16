"""Account service — Iron Rule 4 enforced; dedup via pg_trgm.

Spec: §05.02 accounts-contacts.
"""

from __future__ import annotations

import enum
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import Conflict, NotFound, Validation
from src.models.account import Account, AccountStatus
from src.schemas.account import AccountCreate, AccountDedupCandidate, AccountUpdate
from src.services.countries import canonical_country
from src.services.base import DELETE_ROLES as _DELETE_ROLES
from src.services.base import PIPELINE_WRITE_ROLES, TenantScopedService


def _as_list(v):
    """Normalize a single value or list into a list (for ``col.in_([...])``).
    A single value stays byte-equivalent to the old ``col == value`` path."""
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


#: The separator before a corporate suffix is `[\s,]+`, not `\s+`. With
#: `\s+`, "Blue Ocean Hotels, LLC" peeled "LLC" but left the comma behind —
#: normalized_name became "blue ocean hotels," which does NOT equal the
#: "blue ocean hotels" of its own twin record. 27 accounts carried that
#: artifact and every one of them was invisible to exact-match linking, so
#: D365 contacts and leads for those companies imported UNPARENTED or created
#: a duplicate account. Migration 0069 redefines the SQL mirror and backfills.
_SUFFIX_RX = re.compile(
    r"[\s,]+(inc|inc\.|incorporated|llc|pvt|pvt\.|ltd|ltd\.|limited|gmbh|ag)\s*\.?\s*$",
    re.IGNORECASE,
)

#: Trailing punctuation left by a source that wrote "Golden 1 Credit Union."
#: or "Ross Stores Inc.,". Peeled after the suffix loop so a name that is
#: nothing but punctuation still normalizes to the empty string rather than
#: to a stray comma.
_TRAILING_PUNCT_RX = re.compile(r"[\s,.;]+$")


def _s(v: object) -> str | None:
    """Coerce an audit value to str (None stays None) so the JSON audit
    context is always serializable (UUID / Decimal → str). Enums record their
    VALUE ('under_50m'), not the 'RevenueBand.UNDER_50M' repr."""
    if v is None:
        return None
    if isinstance(v, enum.Enum):
        return str(v.value)
    return str(v)


def normalize_name(name: str) -> str:
    """Mirror of the SQL `pinacca_normalize_name` for app-side consistency.

    Strips chained corporate suffixes (e.g. `Pvt Ltd`, `Pvt. Ltd.`) by
    iteratively peeling the regex from the right until no suffix is
    found. Bounded to 5 iterations as a defensive cap."""
    cleaned = name
    for _ in range(5):
        # Trailing punctuation is peeled FIRST on every pass: a source that
        # wrote "Ross Stores Inc.," hides the suffix behind a comma, and a
        # single strip at the end would run too late to expose it.
        stripped = _TRAILING_PUNCT_RX.sub("", cleaned).strip()
        new = _SUFFIX_RX.sub("", stripped).strip()
        if new == cleaned:
            break
        cleaned = new
    cleaned = _TRAILING_PUNCT_RX.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


class AccountService(TenantScopedService):
    async def dedup_check(
        self,
        name: str,
        *,
        threshold: float | None = None,
        limit: int = 5,
    ) -> list[AccountDedupCandidate]:
        """Fuzzy match candidates via pg_trgm similarity on `normalized_name`.

        Iron Rule 4: explicitly filtered by self.org_id + region scope +
        restricted-partner allow-list (all three layers — see §05.18, §05.19).

        `threshold` defaults from `org_settings.dedup_suggest_threshold`
        (per-org, NFR-11 — Configurable). Pass an explicit float to override.
        """
        norm = normalize_name(name)
        if threshold is None:
            from src.services.org_settings_service import OrgSettingsService
            settings = await OrgSettingsService(self.session, self.actor).get_settings()
            threshold = settings.dedup_suggest_threshold

        # Build region + allow-list clauses for raw SQL — the helpers operate on
        # ORM Select objects, but here we need the same logic in a raw query.
        region_clause = ""
        params: dict[str, Any] = {
            "norm": norm,
            "org_id": self.org_id,
            "threshold": threshold,
            "limit": limit,
            # Raw SQL bypasses db/division_scope.py, so the division partition
            # is stated here explicitly: a Staffing "AT&T" is not a duplicate
            # of the Services one, it is the other division's record.
            "division": self.division,
        }
        if self.is_region_scoped:
            # `= ANY(:region_ids)`, not `= :region_id` — an actor may now hold
            # several regions. The ORM half of this rule lives in
            # `region_predicate`; this is the one query that cannot use it.
            region_clause = " AND region_id = ANY(:region_ids)"
            params["region_ids"] = list(self.effective_region_ids)

        allow_clause = ""
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                return []  # restricted-partner with empty allow-list sees none
            allow_clause = " AND id = ANY(:allow_ids)"
            params["allow_ids"] = list(allow)

        result = await self.session.execute(
            text(
                f"""
                SELECT id, name, normalized_name,
                       similarity(normalized_name, :norm) AS sim
                FROM accounts
                WHERE org_id = :org_id
                  AND division = :division
                  AND is_deleted = FALSE
                  {region_clause}
                  {allow_clause}
                  AND similarity(normalized_name, :norm) >= :threshold
                ORDER BY sim DESC
                LIMIT :limit
                """
            ),
            params,
        )
        return [
            AccountDedupCandidate(
                id=row.id, name=row.name, normalized_name=row.normalized_name, similarity=float(row.sim)
            )
            for row in result.mappings().fetchall()
        ]

    async def create(self, payload: AccountCreate) -> Account:
        # RBAC (2026-07-16): only pipeline-writing roles may create accounts —
        # Marketing / Pre-Sales / Delivery are read-only here.
        self.require_role(*PIPELINE_WRITE_ROLES)
        norm = normalize_name(payload.name)
        # Region-scoped actors may not write outside their region.
        if not self.region_allows(payload.region_id):
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Cannot create an account outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(payload.region_id)},
            )
        # ...and the TENANT layer, which the check above does not cover (R-1).
        await self.assert_region_in_org(payload.region_id)
        # Restricted-partner actors cannot create accounts at all.
        if self.actor.is_restricted_partner:
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Restricted-partner actors cannot create accounts.",
            )
        # Strict exact-match check first
        exact = await self.session.execute(
            select(Account.id)
            .where(Account.org_id == self.org_id)
            .where(Account.normalized_name == norm)
            .where(Account.is_deleted.is_(False))
        )
        if exact.scalar_one_or_none() is not None:
            raise Conflict(
                f"An account with the same normalized name already exists: {norm!r}.",
                details={"normalized_name": norm},
            )

        # FK targets are org-guarded before they're written (F-06). 404-shaped.
        if payload.parent_account_id is not None:
            await self.assert_in_org(Account, payload.parent_account_id, label="Parent account")
        if payload.primary_contact_id is not None:
            # No contact can belong to an account that doesn't exist yet —
            # the primary contact is set on update, after contacts are added.
            raise Validation(
                "A new account cannot have a primary contact yet; add "
                "contacts first, then pick one on the account.",
            )

        account = Account(
            org_id=self.org_id,
            name=payload.name,
            normalized_name=norm,
            domain=payload.domain,
            country=canonical_country(payload.country),
            region_id=payload.region_id,
            industry_type_id=payload.industry_type_id,
            owner_user_id=self.actor.user_id,
            # Account fundamentals (0044) — all optional.
            phone=payload.phone,
            website=payload.website,
            ownership=payload.ownership,
            employee_count=payload.employee_count,
            public_revenue_usd=payload.public_revenue_usd,
            revenue_band=payload.revenue_band,
            parent_account_id=payload.parent_account_id,
            primary_contact_id=payload.primary_contact_id,
            address_street1=payload.address_street1,
            address_street2=payload.address_street2,
            address_city=payload.address_city,
            address_state=payload.address_state,
            address_postal_code=payload.address_postal_code,
            description=payload.description,
            agreement_status=payload.agreement_status,
            agreement_date=payload.agreement_date,
            agreement_end_date=payload.agreement_end_date,
        )
        self.session.add(account)
        try:
            await self.session.flush()
        except IntegrityError as e:
            raise Conflict("Account create failed (integrity).") from e
        await self.write_audit(
            action="account.created",
            entity_type="accounts",
            entity_id=account.id,
            context={"name": account.name, "normalized_name": norm},
        )
        return account

    async def update(self, account_id: uuid.UUID, payload: AccountUpdate) -> Account:
        """Partial update — only fields present on the payload are touched.

        Iron Rule 4 is inherited via `get` (cross-tenant / cross-region
        access raises NotFound before this method writes). Region change
        is gated additionally so region-scoped actors can't move an account
        out of their region. Renames recompute `normalized_name` and run
        the same exact-match dedup as create — a 409 fires if the new
        name collides with an existing account.
        """
        account = await self.get(account_id)
        # RBAC: editing an account is a pipeline-write action (same gate as create).
        self.require_role(*PIPELINE_WRITE_ROLES)
        sent = payload.model_fields_set
        changes: dict[str, dict[str, str | None]] = {}

        if "name" in sent and payload.name is not None and payload.name != account.name:
            new_norm = normalize_name(payload.name)
            if new_norm != account.normalized_name:
                exact = await self.session.execute(
                    select(Account.id)
                    .where(Account.org_id == self.org_id)
                    .where(Account.normalized_name == new_norm)
                    .where(Account.id != account.id)
                    .where(Account.is_deleted.is_(False))
                )
                if exact.scalar_one_or_none() is not None:
                    raise Conflict(
                        f"An account with the same normalized name already exists: {new_norm!r}.",
                        details={"normalized_name": new_norm},
                    )
            changes["name"] = {"prior": account.name, "new": payload.name}
            account.name = payload.name
            account.normalized_name = new_norm

        if "domain" in sent and payload.domain != account.domain:
            changes["domain"] = {"prior": account.domain, "new": payload.domain}
            account.domain = payload.domain

        # Normalised BEFORE the comparison, so re-saving a form that shows
        # "United States" while holding "US" is not recorded as a change to a
        # field nobody edited — and so the audit trail never claims a country
        # moved when only its spelling did.
        if "country" in sent:
            wanted = canonical_country(payload.country)
            if wanted != account.country:
                changes["country"] = {"prior": account.country, "new": wanted}
                account.country = wanted

        if "industry_type_id" in sent and payload.industry_type_id != account.industry_type_id:
            changes["industry_type_id"] = {
                "prior": str(account.industry_type_id) if account.industry_type_id else None,
                "new": str(payload.industry_type_id) if payload.industry_type_id else None,
            }
            account.industry_type_id = payload.industry_type_id

        # Account fundamentals (0044) — simple scalar fields incl. the
        # public_revenue_usd Decimal; per-field diff (only present keys change).
        scalar_fields = (
            "phone", "website", "ownership", "employee_count", "revenue_band",
            "public_revenue_usd", "address_street1", "address_street2",
            "address_city", "address_state", "address_postal_code", "description",
            "agreement_status", "agreement_date", "agreement_end_date",
        )
        for f in scalar_fields:
            if f in sent and getattr(payload, f) != getattr(account, f):
                changes[f] = {
                    "prior": _s(getattr(account, f)),
                    "new": _s(getattr(payload, f)),
                }
                setattr(account, f, getattr(payload, f))

        # FK fields — org-guarded before write (F-06). Setting to None clears.
        new_parent = payload.parent_account_id
        if "parent_account_id" in sent and new_parent != account.parent_account_id:
            if new_parent is not None:
                if new_parent == account.id:
                    from src.core.exceptions import Validation
                    raise Validation("An account cannot be its own parent.")
                await self.assert_in_org(Account, new_parent, label="Parent account")
            changes["parent_account_id"] = {
                "prior": _s(account.parent_account_id), "new": _s(new_parent),
            }
            account.parent_account_id = new_parent

        new_pc = payload.primary_contact_id
        if "primary_contact_id" in sent and new_pc != account.primary_contact_id:
            if new_pc is not None:
                # The primary contact must be one of THIS account's contacts.
                await self.assert_contact_on_account(new_pc, account.id)
            changes["primary_contact_id"] = {
                "prior": _s(account.primary_contact_id), "new": _s(new_pc),
            }
            account.primary_contact_id = new_pc

        if "region_id" in sent and payload.region_id is not None and payload.region_id != account.region_id:
            # Region-scoped actors cannot move an account to a region
            # they don't own.
            if not self.region_allows(payload.region_id):
                from src.core.exceptions import PermissionDenied
                raise PermissionDenied(
                    "Cannot move an account to a region outside your scope.",
                )
            await self.assert_region_in_org(payload.region_id)  # R-1
            changes["region_id"] = {
                "prior": str(account.region_id),
                "new": str(payload.region_id),
            }
            account.region_id = payload.region_id

        if not changes:
            return account  # no-op

        try:
            await self.session.flush()
        except IntegrityError as e:
            raise Conflict("Account update failed (integrity).") from e
        await self.write_audit(
            action="account.updated",
            entity_type="accounts",
            entity_id=account.id,
            context={"changes": changes},
        )
        return account

    async def get(self, account_id: uuid.UUID) -> Account:
        # Iron Rule 4 — all three layers:
        #   1. Tenancy: explicit org_id filter
        #   2. Region:  apply_region_scope on Account.region_id (non-leadership only)
        #   3. Restricted-partner: apply_restricted_partner_scope on Account.id
        # Cross-tenant or cross-region access returns 404 (NotFound), not 403,
        # to avoid leaking existence — §05.18 acceptance criterion.
        stmt = (
            select(Account)
            .where(Account.org_id == self.org_id)
            .where(Account.id == account_id)
            .where(Account.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Account.region_id)
        stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
        result = await self.session.execute(stmt)
        account = result.scalar_one_or_none()
        if account is None:
            raise NotFound("Account not found.")
        return account

    # Grid sort allowlist (always includes a date). Unknown → created_at.
    # "industry" dropped (UAT fix 2026-08-25): the column is now a catalog FK
    # (industry_type_id) — sorting by it would order accounts by a random
    # UUID, not the industry name, which is worse than not sorting at all.
    # A name-based sort would need a join this allowlist doesn't support;
    # the column is `defaultHidden: true` in the grid, so this is a minor,
    # deliberate trade-off rather than an oversight.
    _SORT_COLUMNS: ClassVar[dict[str, str]] = {
        "name": "name", "created": "created_at", "updated": "updated_at",
        "status": "account_status",
    }

    async def list(
        self, *, q: str | None = None,
        status: AccountStatus | list[AccountStatus] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        sort: str | None = None,
        order: str = "desc", date_from: str | None = None,
        date_to: str | None = None,
        #: Public-revenue window, INCLUSIVE [min, max] -- money, not a period,
        #: so both ends are inclusive (see the note at the filter below).
        revenue_min: Decimal | None = None,
        revenue_max: Decimal | None = None,
        #: Per-COLUMN text filter (the Name column's header funnel). Narrows
        #: the NAME only, unlike `q` which also matches the industry.
        name_contains: str | None = None,
        #: Specific accounts, BY ID. The Account column's header filter is a
        #: searchable multi-select, and "is any of these three companies" is a
        #: different question from `name_contains` — two firms can share a name
        #: fragment, so filtering by the text would quietly widen the answer.
        #: Also what resolves ids back to names when a saved view is restored.
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: Industry, by catalogue id. Enumerable, so it is a plain multi-select.
        industry_type_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: Staffing (0098): agreement status (`none` matches NULL too), and
        #: DORMANT = no activity in `dormant_days` (derived, never stored).
        agreement_status: list[str] | None = None,
        dormant_days: int | None = None,
        #: Staffing summary-card drills. Each is the SAME rule as the card it
        #: opens (StaffingService.accounts_summary), so a clicked card lists
        #: exactly the number it shows.
        has_agreement: bool = False,
        has_open_leads: bool = False,
        has_leads: bool = False,
        has_open_requirements: bool = False,
        limit: int = 50, offset: int = 0,
    ) -> tuple[list[Account], int]:
        from sqlalchemy import func

        # Iron Rule 4 — all three layers (see `get` for details).
        items_stmt = (
            select(Account)
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(False))
        )
        items_stmt = self.apply_region_scope(items_stmt, Account.region_id)
        items_stmt = self.apply_ownership_scope(items_stmt, Account.owner_user_id)
        items_stmt = await self.apply_restricted_partner_scope(items_stmt, Account.id)

        total_stmt = (
            select(func.count(Account.id))
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(False))
        )
        total_stmt = self.apply_region_scope(total_stmt, Account.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Account.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Account.id)

        if q and q.strip():
            from src.models.industry_type import IndustryType

            like = f"%{q.strip()}%"
            # Industry is now a catalog FK (UAT fix 2026-08-25) — match by the
            # linked name via a subquery rather than a column that no longer
            # exists on Account, so a text search still finds an account by
            # its industry the same way it did before.
            cond = Account.name.ilike(like) | Account.industry_type_id.in_(
                select(IndustryType.id).where(IndustryType.name.ilike(like))
            )
            items_stmt = items_stmt.where(cond)
            total_stmt = total_stmt.where(cond)
        # PER-COLUMN name filter. Deliberately NOT `q`: that one also matches
        # the industry, so a funnel in the Name column header driven by it
        # would return accounts whose name does not contain the text at all.
        if name_contains and name_contains.strip():
            name_cond = Account.name.ilike(f"%{name_contains.strip()}%")
            items_stmt = items_stmt.where(name_cond)
            total_stmt = total_stmt.where(name_cond)

        # Categorical filters accept a single value or a list (multi-value);
        # a single value → `col.in_([one])` ≡ the old `col == value`.
        if owner_user_id is not None:
            c = Account.owner_user_id.in_(_as_list(owner_user_id))
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if status is not None:
            c = Account.account_status.in_(_as_list(status))
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if region_id is not None:
            c = Account.region_id.in_(_as_list(region_id))
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if account_id is not None:
            c = Account.id.in_(_as_list(account_id))
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if industry_type_id is not None:
            c = Account.industry_type_id.in_(_as_list(industry_type_id))
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if agreement_status:
            from sqlalchemy import or_ as _or

            vals = [v for v in agreement_status if v != "none"]
            conds = []
            if vals:
                conds.append(Account.agreement_status.in_(vals))
            if "none" in agreement_status:
                conds.append(Account.agreement_status.is_(None))
                conds.append(Account.agreement_status == "none")
            c = _or(*conds)
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if dormant_days is not None and dormant_days > 0:
            from datetime import UTC as _UTC
            from datetime import datetime as _dt
            from datetime import timedelta as _td

            from src.models.activity_transcript import Activity as _Act

            from src.models.contact import Contact as _C
            from src.models.lead import Lead as _L

            # Contact with an account is an activity logged on the account, on
            # one of its contacts or on one of its leads — and a scheduled
            # (future) activity is not contact yet. Same rule as the Staffing
            # cards (StaffingService._last_touch_by_account).
            _eff = func.coalesce(_Act.account_id, _C.account_id, _L.account_id)
            _now = _dt.now(_UTC)
            recent = (
                select(_eff)
                .select_from(_Act)
                .outerjoin(_C, _C.id == _Act.contact_id)
                .outerjoin(_L, _L.id == _Act.lead_id)
                .where(_Act.org_id == self.org_id)
                .where(_eff.is_not(None))
                .where(_Act.occurred_at >= _now - _td(days=dormant_days))
                .where(_Act.occurred_at <= _now)
            )
            c = Account.id.not_in(recent)
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if has_agreement:
            # "With agreement" card: an MSA that is active or expiring — an
            # MSA past its end date no longer counts (staffing_rules
            # .agreement_state).
            from datetime import UTC as _UTC
            from datetime import datetime as _dt

            from sqlalchemy import or_ as _or

            _today = _dt.now(_UTC).date()
            c = (Account.agreement_status == "msa_active") & _or(
                Account.agreement_end_date.is_(None), Account.agreement_end_date >= _today
            )
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if has_open_leads or has_leads:
            # "Open leads" card (Accounts) and "Accounts with leads" card
            # (Leads, any status — StaffingService.leads_summary).
            from src.models.lead import Lead as _Lead
            from src.models.lead import LeadStatus as _LeadStatus

            _open = (
                _LeadStatus.NEW, _LeadStatus.ATTEMPTING_CONTACT,
                _LeadStatus.ENGAGED, _LeadStatus.QUALIFIED,
            )
            open_leads = (
                select(_Lead.account_id)
                .where(_Lead.org_id == self.org_id)
                .where(_Lead.is_deleted.is_(False))
                .where(_Lead.account_id.is_not(None))
            )
            if has_open_leads:
                open_leads = open_leads.where(_Lead.status.in_(_open))
            open_leads = self.apply_region_scope(open_leads, _Lead.region_id)
            open_leads = self.apply_ownership_scope(open_leads, _Lead.owner_user_id)
            c = Account.id.in_(open_leads)
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        if has_open_requirements:
            from src.models.requirement import Requirement as _Req

            open_reqs = (
                select(_Req.account_id)
                .where(_Req.org_id == self.org_id)
                .where(_Req.is_deleted.is_(False))
                .where(_Req.status == "open")
            )
            open_reqs = self.apply_region_scope(open_reqs, _Req.region_id)
            open_reqs = self.apply_ownership_scope(open_reqs, _Req.owner_user_id)
            c = Account.id.in_(open_reqs)
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        # Date-range filter on created_at — an INSTANT column, so the bounds are
        # UTC instants derived from the user's LOCAL day (the client converts in
        # its timezone; parse_utc_bound tolerates a bare date as a UTC day edge).
        # Compare the raw timestamptz, NOT func.date(): a UTC-day cast would put
        # a late-evening IST record on the wrong day.
        from src.services.timezone import parse_utc_bound
        _from = parse_utc_bound(date_from, end_of_day=False)
        _to = parse_utc_bound(date_to, end_of_day=True)
        if _from is not None:
            c = Account.created_at >= _from
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)
        if _to is not None:
            c = Account.created_at <= _to
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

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
        #
        # Applied to BOTH statements by hand because this service has no shared
        # conds list -- every filter above does the same. Miss one and the
        # filtered total reports the unfiltered count (CTO-REVIEW-V1 M-7).
        if revenue_min is not None:
            c = Account.public_revenue_usd >= revenue_min
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)
        if revenue_max is not None:
            c = Account.public_revenue_usd <= revenue_max
            items_stmt = items_stmt.where(c)
            total_stmt = total_stmt.where(c)

        col = getattr(Account, self._SORT_COLUMNS.get((sort or "").strip().lower(), "created_at"))
        col = col.asc() if str(order).lower() == "asc" else col.desc()
        # `id` tiebreaker: rows sharing the sort value (a bulk import's
        # identical created_at) otherwise paginate non-deterministically.
        items_stmt = items_stmt.order_by(col, Account.id).limit(limit).offset(offset)
        items = (await self.session.execute(items_stmt)).scalars().all()
        total = int((await self.session.execute(total_stmt)).scalar_one() or 0)
        return list(items), total

    async def reassign(
        self, account_id: uuid.UUID, new_owner_user_id: uuid.UUID
    ) -> Account:
        """Change the account's owner (mirrors LeadService.reassign — same
        gate, same shared owner guard, same audit shape). Built 2026-08-04:
        AccountUpdate's docstring promised a dedicated owner endpoint that
        never existed, which left imported records stuck on the importer."""
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        acct = await self.get(account_id)
        await self.assert_assignable_owner(new_owner_user_id)
        prior = acct.owner_user_id
        acct.owner_user_id = new_owner_user_id
        await self.write_audit(
            action="account.owner_changed",
            entity_type="accounts",
            entity_id=acct.id,
            context={"prior": str(prior), "new": str(new_owner_user_id)},
        )
        return acct

    # ---- CRUD lifecycle (soft-delete-only standard) --------------------------

    async def set_active(self, account_id: uuid.UUID, *, active: bool) -> Account:
        """Enable/disable an account (reversible). Disable → INACTIVE; enable →
        PROSPECT (a neutral active state — a re-won deal restores customer
        status). Owner or manager+; IR-4 via get; audited."""
        acct = await self.get(account_id)
        if acct.owner_user_id != self.actor.user_id:
            self.require_role(*_DELETE_ROLES)
        new_status = AccountStatus.PROSPECT if active else AccountStatus.INACTIVE
        if acct.account_status == new_status:
            return acct
        prior = acct.account_status
        acct.account_status = new_status
        await self.write_audit(
            action="account.reactivated" if active else "account.deactivated",
            entity_type="accounts",
            entity_id=acct.id,
            context={"prior": prior.value if hasattr(prior, "value") else str(prior)},
        )
        await self.session.flush()
        return acct

    async def soft_delete(self, account_id: uuid.UUID) -> None:
        """Soft-delete (recoverable) — drops the account out of every list/read.
        No hard delete anywhere (protects BoB/forecast/audit). Manager+ only;
        an owner deactivates rather than deletes. IR-4 via get; audited."""
        self.require_role(*_DELETE_ROLES)
        acct = await self.get(account_id)
        acct.is_deleted = True
        acct.deleted_at = datetime.now(UTC)
        acct.deleted_by = self.actor.user_id
        await self.write_audit(
            action="account.deleted",
            entity_type="accounts",
            entity_id=acct.id,
            context={"by_role": self.actor.role},
        )
        await self.session.flush()

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Account], int]:
        """Soft-deleted accounts this actor may see — the recycle-bin read.

        Iron Rule 4 applies exactly as in `list`: org, region and
        restricted-partner. Kept as its own query rather than a flag on `list`
        so a deleted row can never surface in a normal listing by accident.
        Role gating belongs to the caller (RecycleBinService).
        """
        from sqlalchemy import func

        items = (
            select(Account)
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(True))
        )
        items = self.apply_region_scope(items, Account.region_id)
        items = self.apply_ownership_scope(items, Account.owner_user_id)
        items = await self.apply_restricted_partner_scope(items, Account.id)
        total_stmt = (
            select(func.count(Account.id))
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(True))
        )
        total_stmt = self.apply_region_scope(total_stmt, Account.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Account.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Account.id)
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Account.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_by_ids(
        self, ids: list[uuid.UUID], *, include_deleted: bool
    ) -> list[Account]:
        """IR-4-scoped fetch of the given account ids (out-of-scope ids are
        silently dropped, never leaked). include_deleted=True is needed to
        reach soft-deleted rows for restore."""
        from sqlalchemy import select as _select

        stmt = _select(Account).where(Account.org_id == self.org_id).where(Account.id.in_(ids))
        if not include_deleted:
            stmt = stmt.where(Account.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Account.region_id)
        stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def bulk_soft_delete(self, ids: list[uuid.UUID]) -> int:
        """Soft-delete many accounts (recoverable). Manager+; IR-4 scoped;
        audited per row. Returns the count actually flipped."""
        self.require_role(*_DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Account, ids, label="accounts")  # ISO-06
        now = datetime.now(UTC)
        n = 0
        for acct in await self._scoped_by_ids(ids, include_deleted=False):
            acct.is_deleted = True
            acct.deleted_at = now
            acct.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="account.deleted", entity_type="accounts", entity_id=acct.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        await self.session.flush()
        return n

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        """Undo a bulk soft-delete — flip is_deleted back to False. Manager+;
        IR-4 scoped (include_deleted so we can reach the deleted rows)."""
        self.require_role(*_DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Account, ids, label="accounts")  # ISO-06
        n = 0
        for acct in await self._scoped_by_ids(ids, include_deleted=True):
            if not acct.is_deleted:
                continue
            acct.is_deleted = False
            acct.deleted_at = None
            acct.deleted_by = None
            n += 1
            await self.write_audit(
                action="account.restored", entity_type="accounts", entity_id=acct.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        await self.session.flush()
        return n
