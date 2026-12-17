
from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import Conflict
from src.core.logging import get_logger
from src.models.account import Account, AccountStatus
from src.models.contact import Contact
from src.services.account_service import normalize_name
from src.services.countries import canonical_country
from src.services.base import TenantScopedService

log = get_logger(__name__)


STAGE_REMAP = {
    "Qualify": "qualifying",
    "Develop": "developing",
    "Propose": "proposing",
    "Close": "closing",
    "Won": "won",
    "Lost": "lost",
}

STATUS_REMAP = {
    "won": "won",
    "lost": "lost",
    "canceled": "lost",
    "cancelled": "lost",
}

ODATA_SALESSTAGE_REMAP = {
    0: "qualifying",
    1: "developing",
    2: "proposing",
    3: "closing",
}

ODATA_STATECODE_REMAP = {1: "won", 2: "lost"}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(raw: str | None) -> str | None:
    if not raw:
        return None
    first = re.split(r"[,;]", raw)[0].strip()
    return first if _EMAIL_RE.match(first) else None


def name_from_email(email: str) -> tuple[str, str] | None:
    local = (email or "").split("@")[0].strip().lower()
    if not local:
        return None
    if local in _ROLE_LOCALPARTS:
        return None
    local = local.split("+", 1)[0]
    parts = [p for p in re.split(r"[._\-]+", local) if p and not p.isdigit()]
    if not parts:
        return None
    words = [p.capitalize() for p in parts]
    if len(words) == 1:
        return words[0], ""
    return words[0], " ".join(words[1:])


_ROLE_LOCALPARTS = frozenset({
    "info", "sales", "support", "admin", "administrator", "postmaster",
    "noreply", "no-reply", "donotreply", "contact", "hello", "help",
    "webmaster", "office", "team", "mail", "enquiries", "inquiries",
    "marketing", "billing", "accounts", "hr", "careers", "jobs", "privacy",
    "security", "abuse", "root",
})


def relaxed_account_name(name: str) -> str:
    base = normalize_name(name)
    base = re.sub(r"\s*\([^)]*\)\s*$", "", base)
    base = re.sub(r"[-/]+", " ", base)
    base = re.sub(r"[^a-z0-9 ]+", "", base)
    return re.sub(r"\s+", " ", base).strip()


def parse_money(raw: object) -> "Decimal | None":
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", text)
    if cleaned in {"", "-", ".", "-."}:
        return None
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


@dataclass
class DedupCandidate:
    incoming_name: str
    incoming_row: dict[str, str]
    matches: list[dict[str, str]] = field(default_factory=list)


@dataclass
class MigrationReport:
    total_rows: int = 0
    accounts_created: int = 0
    accounts_dedup_skipped: int = 0
    contacts_created: int = 0
    contacts_dedup_skipped: int = 0
    leads_created: int = 0
    leads_dedup_skipped: int = 0
    opportunities_created: int = 0
    opportunities_dedup_skipped: int = 0
    errors: list[str] = field(default_factory=list)
    dedup_queue: list[DedupCandidate] = field(default_factory=list)
    owner_unmatched: dict[str, int] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return not self.errors


from src.services.import_provenance import (  # noqa: E402
    SOURCE_CREATED_HEADERS,
    apply_source_created,
    parse_source_created,
    source_created_from_row,
)

__all__ = [
    "SOURCE_CREATED_HEADERS",
    "apply_source_created",
    "parse_source_created",
    "source_created_from_row",
]


class DynamicsMigrationService(TenantScopedService):

    async def _claim_pull(self, entity: str) -> "MigrationRun":
        from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

        run = MigrationRun(
            org_id=self.org_id,
            connector=ODATA_CONNECTOR,
            entity=entity,
            run_by_user_id=self.actor.user_id,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(run)
                await self.session.flush()
        except IntegrityError as exc:
            raise Conflict(
                f"A Dynamics OData {entity} pull is already running for this "
                "org. Wait for it to finish, then run it again."
            ) from exc
        return run

    async def last_pull(self, entity: str):
        from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

        return (
            await self.session.execute(
                select(MigrationRun)
                .where(MigrationRun.org_id == self.org_id)
                .where(MigrationRun.connector == ODATA_CONNECTOR)
                .where(MigrationRun.entity == entity)
                .where(MigrationRun.completed_at.isnot(None))
                .order_by(MigrationRun.completed_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    @staticmethod
    def _finalize_one_time_pull(run: "MigrationRun", report: MigrationReport) -> None:
        from datetime import UTC, datetime

        run.completed_at = datetime.now(UTC)
        run.rows_total = report.total_rows
        run.rows_created = (
            report.accounts_created
            + report.contacts_created
            + report.leads_created
            + report.opportunities_created
        )
        run.rows_skipped = (
            report.accounts_dedup_skipped
            + report.contacts_dedup_skipped
            + report.leads_dedup_skipped
            + report.opportunities_dedup_skipped
        )
        run.error_count = len(report.errors)

    async def ingest_accounts_csv(
        self,
        *,
        csv_text: str,
        region_id: uuid.UUID,
        auto_merge_threshold: float | None = None,
        suggest_threshold: float | None = None,
    ) -> MigrationReport:
        self.require_role("sales_ops", "org_admin", "super_admin")

        if auto_merge_threshold is None or suggest_threshold is None:
            from src.services.org_settings_service import OrgSettingsService
            settings = await OrgSettingsService(self.session, self.actor).get_settings()
            if auto_merge_threshold is None:
                auto_merge_threshold = settings.dedup_auto_merge_threshold
            if suggest_threshold is None:
                suggest_threshold = settings.dedup_suggest_threshold
        if suggest_threshold > auto_merge_threshold:
            raise Conflict(
                "suggest_threshold must be ≤ auto_merge_threshold.",
            )

        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))
        required = {"name"}
        if not required.issubset({f.lower() for f in (reader.fieldnames or [])}):
            raise Conflict("CSV must include columns: name (others optional).")

        for row in reader:
            report.total_rows += 1
            name = (row.get("name") or row.get("Name") or "").strip()
            if not name:
                report.errors.append(f"row {report.total_rows}: missing name")
                continue
            norm = normalize_name(name)

            sim_result = await self.session.execute(
                text(
                    """
                    SELECT id, name, normalized_name,
                           similarity(normalized_name, :norm) AS sim
                    FROM accounts
                    WHERE org_id = :org_id
                      AND is_deleted = FALSE
                      AND similarity(normalized_name, :norm) >= :suggest_th
                    ORDER BY sim DESC
                    LIMIT 5
                    """
                ),
                {"norm": norm, "org_id": self.org_id,
                 "suggest_th": suggest_threshold},
            )
            matches = list(sim_result.mappings().fetchall())

            if matches and matches[0]["sim"] >= auto_merge_threshold:
                report.accounts_dedup_skipped += 1
                continue
            if matches:
                report.dedup_queue.append(
                    DedupCandidate(
                        incoming_name=name,
                        incoming_row=dict(row),
                        matches=[
                            {
                                "id": str(m["id"]),
                                "name": m["name"],
                                "normalized_name": m["normalized_name"],
                                "similarity": float(m["sim"]),
                            }
                            for m in matches
                        ],
                    )
                )
                continue

            account = Account(
                org_id=self.org_id,
                name=name,
                normalized_name=norm,
                domain=row.get("domain") or row.get("website") or None,
                country=canonical_country(row.get("country")),
                region_id=region_id,
                industry_type_id=await self._resolve_industry_type_id(row.get("industry")),
                account_status=AccountStatus.PROSPECT,
                owner_user_id=await self._owner_for_row(dict(row), report),
            )
            apply_source_created(account, source_created_from_row(dict(row)))
            self.session.add(account)
            await self.session.flush()
            await self.write_audit(
                action="account.created_via_migration",
                entity_type="accounts",
                entity_id=account.id,
                context={"source": "d365_csv", "name": name},
            )
            report.accounts_created += 1

        await self.write_audit(
            action="migration.accounts_csv_processed",
            entity_type="organizations",
            entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.accounts_created,
                "auto_merged": report.accounts_dedup_skipped,
                "queue_size": len(report.dedup_queue),
                "errors": len(report.errors),
            },
        )
        return report

    async def resolve_dedup(
        self,
        *,
        action: str,
        target_account_id: uuid.UUID | None,
        incoming_row: dict[str, str],
        region_id: uuid.UUID,
    ) -> uuid.UUID | None:
        self.require_role("sales_ops", "org_admin", "super_admin")
        name = (incoming_row.get("name") or "").strip()
        if not name:
            raise Conflict("incoming_row.name required")
        norm = normalize_name(name)

        if action == "skip":
            await self.write_audit(
                action="migration.dedup_skipped",
                entity_type="accounts",
                entity_id=target_account_id,
                context={"incoming_name": name},
            )
            return None

        if action == "create_new":
            account = Account(
                org_id=self.org_id,
                name=name,
                normalized_name=norm,
                domain=incoming_row.get("domain") or None,
                country=canonical_country(incoming_row.get("country")),
                region_id=region_id,
                industry_type_id=await self._resolve_industry_type_id(incoming_row.get("industry")),
                account_status=AccountStatus.PROSPECT,
                owner_user_id=self.actor.user_id,
            )
            apply_source_created(
                account, source_created_from_row(dict(incoming_row)),
            )
            self.session.add(account)
            await self.session.flush()
            await self.write_audit(
                action="migration.dedup_created_new",
                entity_type="accounts",
                entity_id=account.id,
                context={"incoming_name": name},
            )
            return account.id

        if action == "merge":
            if target_account_id is None:
                raise Conflict("target_account_id required for merge action")
            existing = await self.session.execute(
                select(Account)
                .where(Account.org_id == self.org_id)
                .where(Account.id == target_account_id)
            )
            target = existing.scalar_one_or_none()
            if target is None:
                raise Conflict("target_account_id not found in this tenant")
            await self.write_audit(
                action="migration.dedup_merged",
                entity_type="accounts",
                entity_id=target.id,
                context={"incoming_name": name, "target_name": target.name},
            )
            return target.id

        raise Conflict(f"Unknown action: {action}")

    async def ingest_contacts_csv(
        self, *, csv_text: str, default_account_id: uuid.UUID | None = None
    ) -> MigrationReport:
        self.require_role("sales_ops", "org_admin", "super_admin")
        if default_account_id is not None:
            await self.assert_account_visible(default_account_id)
        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))

        for row in reader:
            report.total_rows += 1
            raw_email = (row.get("email") or row.get("Email") or "").strip()
            email = clean_email(raw_email) if raw_email else None
            if raw_email and email is None:
                report.errors.append(
                    f"row {report.total_rows}: invalid email {raw_email[:60]!r}"
                )
                continue

            account_name = (row.get("account") or row.get("Account") or "").strip()
            account_id = (
                await self._resolve_account_id(account_name)
                if account_name else None
            )
            if account_id is None:
                account_id = default_account_id
            if account_id is None and account_name:
                report.errors.append(
                    f"row {report.total_rows}: account {account_name!r} not found"
                )
                continue

            first = (row.get("first_name") or row.get("FirstName") or "").strip()
            last = (row.get("last_name") or row.get("LastName") or "").strip()
            if not first and not last:
                derived = name_from_email(email)
                if derived is not None:
                    first, last = derived
            first = first or "Unknown"
            last = last or ("" if first != "Unknown" else "Contact")

            if email is None and first == "Unknown" and last == "Contact":
                report.errors.append(
                    f"row {report.total_rows}: no email and no name — nothing to import"
                )
                continue

            dup = select(Contact.id).where(Contact.org_id == self.org_id)
            if email is not None:
                dup = dup.where(func.lower(Contact.email) == email.lower())
            else:
                dup = (
                    dup.where(Contact.email.is_(None))
                    .where(func.lower(Contact.first_name) == first.lower())
                    .where(func.lower(Contact.last_name) == last.lower())
                )
                dup = (
                    dup.where(Contact.account_id == account_id)
                    if account_id is not None
                    else dup.where(Contact.account_id.is_(None))
                )
            if (await self.session.execute(dup.limit(1))).first():
                report.contacts_dedup_skipped += 1
                continue

            contact = Contact(
                org_id=self.org_id,
                account_id=account_id,
                first_name=first,
                last_name=last,
                email=email,
                phone=row.get("phone") or None,
                title=row.get("title") or None,
                linkedin_url=row.get("linkedin_url") or None,
                owner_user_id=await self._owner_for_row(dict(row), report),
            )
            apply_source_created(contact, source_created_from_row(dict(row)))
            self.session.add(contact)
            report.contacts_created += 1

        await self.session.flush()
        await self.write_audit(
            action="migration.contacts_csv_processed",
            entity_type="organizations",
            entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.contacts_created,
                "skipped_existing": report.contacts_dedup_skipped,
                "errors": len(report.errors),
            },
        )
        return report

    async def _owner_for_row(
        self, data: dict, report: MigrationReport
    ) -> uuid.UUID | None:
        if not ((data.get("owner_email") or "").strip()
                or (data.get("owner_name") or "").strip()):
            return None
        try:
            return await self.resolve_owner_id(data)
        except Exception:  # noqa: BLE001 — Validation from the shared resolver
            who = " ".join(
                x for x in [
                    (data.get("owner_name") or "").strip(),
                    f"<{(data.get('owner_email') or '').strip()}>"
                    if (data.get("owner_email") or "").strip() else "",
                ] if x
            ) or "(unnamed)"
            report.owner_unmatched[who] = report.owner_unmatched.get(who, 0) + 1
            return None

    async def _resolve_account_id(self, account_name: str) -> uuid.UUID | None:
        norm = normalize_name(account_name)
        row = (
            await self.session.execute(
                select(Account.id)
                .where(Account.org_id == self.org_id)
                .where(Account.is_deleted.is_(False))
                .where(Account.normalized_name == norm)
                .limit(1)
            )
        ).first()
        if row:
            return row[0]

        target = relaxed_account_name(account_name)
        if not target:
            return None
        relaxed_col = func.trim(
            func.regexp_replace(
                func.regexp_replace(
                    func.regexp_replace(
                        func.regexp_replace(
                            Account.normalized_name, r"\s*\([^)]*\)\s*$", ""
                        ),
                        r"[-/]+", " ", "g",
                    ),
                    r"[^a-z0-9 ]+", "", "g",
                ),
                r"\s+", " ", "g",
            )
        )
        candidates = (
            await self.session.execute(
                select(Account.id, Account.name)
                .where(Account.org_id == self.org_id)
                .where(Account.is_deleted.is_(False))
                .where(relaxed_col == target)
                .limit(3)
            )
        ).all()
        if len(candidates) == 1:
            log.info(
                "migration.account_matched_relaxed",
                source_name=account_name,
                matched_name=candidates[0][1],
                account_id=str(candidates[0][0]),
            )
            return candidates[0][0]
        if len(candidates) > 1:
            log.warning(
                "migration.account_match_ambiguous",
                source_name=account_name,
                candidates=[c[1] for c in candidates],
                resolution="refused — fix the source name or the account names",
            )
        return None

    async def _resolve_industry_type_id(self, named: str | None) -> uuid.UUID | None:
        from src.services.industry_type_resolver import resolve_industry_type_id

        return await resolve_industry_type_id(self.session, named)

    async def _resolve_service_offering_id(
        self, row_offering: str | None, default_id: uuid.UUID | None
    ) -> uuid.UUID:
        from src.models.service_offering import ServiceOffering

        if row_offering:
            found = (
                await self.session.execute(
                    select(ServiceOffering.id)
                    .where(ServiceOffering.org_id == self.org_id)
                    .where(func.lower(ServiceOffering.name) == row_offering.lower())
                    .limit(1)
                )
            ).first()
            if found:
                return found[0]
        if default_id is not None:
            return default_id
        fallback = (
            await self.session.execute(
                select(ServiceOffering)
                .where(ServiceOffering.org_id == self.org_id)
                .where(ServiceOffering.code == "MIGRATED")
                .limit(1)
            )
        ).scalar_one_or_none()
        if fallback is None:
            fallback = ServiceOffering(
                org_id=self.org_id, name="Migrated — Unspecified", code="MIGRATED"
            )
            self.session.add(fallback)
            await self.session.flush()
        return fallback.id

    async def ingest_opportunities_csv(
        self,
        *,
        csv_text: str,
        region_id: uuid.UUID,
        default_service_offering_id: uuid.UUID | None = None,
    ) -> MigrationReport:
        from datetime import UTC, date, datetime
        from decimal import Decimal, InvalidOperation

        from src.models.opportunity import CloseOutcome, Opportunity, OppStage
        from src.services.opportunity_service import OpportunityService

        self.require_role("sales_ops", "org_admin", "super_admin")

        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))
        fields = {f.lower() for f in (reader.fieldnames or [])}
        if not {"name", "account"}.issubset(fields):
            raise Conflict("CSV must include columns: name, account.")

        opp_svc = OpportunityService(self.session, self.actor)

        def _g(row: dict, *keys: str) -> str:
            for k in keys:
                for variant in (k, k.title(), k.upper(), k.capitalize()):
                    if row.get(variant):
                        return str(row[variant]).strip()
            return ""

        for row in reader:
            report.total_rows += 1
            name = _g(row, "name")
            account_name = _g(row, "account")
            if not name or not account_name:
                report.errors.append(
                    f"row {report.total_rows}: missing name or account"
                )
                continue

            account_id = await self._resolve_account_id(account_name)
            if account_id is None:
                report.errors.append(
                    f"row {report.total_rows}: account {account_name!r} not "
                    "found — import accounts first"
                )
                continue

            source_record_id = _g(row, "source_record_id") or None
            if source_record_id:
                already = (
                    await self.session.execute(
                        select(Opportunity.id)
                        .where(Opportunity.org_id == self.org_id)
                        .where(Opportunity.source_system == "dynamics")
                        .where(Opportunity.source_record_id == source_record_id)
                        .limit(1)
                    )
                ).first()
                if already:
                    report.opportunities_dedup_skipped += 1
                    continue

            offering_id = await self._resolve_service_offering_id(
                _g(row, "service_offering") or None, default_service_offering_id
            )

            amount = parse_money(_g(row, "amount", "estimated_value", "tcv"))
            currency = (_g(row, "currency") or "USD")[:3].upper()

            prob_str = _g(row, "probability")
            try:
                probability = max(0, min(100, int(float(prob_str)))) if prob_str else 0
            except (ValueError, TypeError):
                probability = 0

            cd_str = _g(row, "close_date", "actualclosedate", "estimatedclosedate")
            close_dt: date | None = None
            if cd_str:
                try:
                    close_dt = date.fromisoformat(cd_str[:10])
                except ValueError:
                    close_dt = None

            try:
                opp = await opp_svc.create(
                    name=name,
                    account_id=account_id,
                    service_offering_id=offering_id,
                    region_id=region_id,
                    tcv_currency=currency,
                    tcv_amount=amount,
                    expected_close_date=close_dt,
                    probability_pct=probability,
                    owner_user_id=await self._owner_for_row(dict(row), report),
                )
            except Exception as exc:
                report.errors.append(f"row {report.total_rows}: {str(exc)[:160]}")
                continue

            if source_record_id:
                opp.source_system = "dynamics"
                opp.source_record_id = source_record_id

            apply_source_created(opp, source_created_from_row(dict(row)))

            stage_code = STAGE_REMAP.get(_g(row, "stage"))
            if stage_code in {s.value for s in OppStage}:
                opp.stage = OppStage(stage_code)
                opp.stage_changed_at = datetime.now(UTC)

            outcome = STATUS_REMAP.get(_g(row, "status").lower())
            if outcome == "won":
                opp.close_outcome = CloseOutcome.WON
                opp.close_outcome_at = (
                    datetime.combine(close_dt, datetime.min.time(), tzinfo=UTC)
                    if close_dt else datetime.now(UTC)
                )
            elif outcome == "lost":
                opp.close_outcome = CloseOutcome.LOST
                opp.close_outcome_at = (
                    datetime.combine(close_dt, datetime.min.time(), tzinfo=UTC)
                    if close_dt else datetime.now(UTC)
                )

            await self.session.flush()
            await self.write_audit(
                action="opportunity.created_via_migration",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "source": "d365_csv",
                    "name": name,
                    "account": account_name,
                    "stage": opp.stage.value,
                    "close_outcome": opp.close_outcome.value if opp.close_outcome else None,
                },
            )
            report.opportunities_created += 1

        await self.write_audit(
            action="migration.opportunities_csv_processed",
            entity_type="organizations",
            entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.opportunities_created,
                "errors": len(report.errors),
            },
        )
        return report

    async def ingest_accounts_odata(
        self,
        *,
        region_id: uuid.UUID,
        auto_merge_threshold: float | None = None,
        suggest_threshold: float | None = None,
    ) -> MigrationReport:
        from src.integrations.dynamics_odata import iter_accounts
        from src.services.org_settings_service import OrgSettingsService

        self.require_role("sales_ops", "org_admin", "super_admin")
        run = await self._claim_pull("accounts")

        if auto_merge_threshold is None or suggest_threshold is None:
            settings = await OrgSettingsService(self.session, self.actor).get_settings()
            if auto_merge_threshold is None:
                auto_merge_threshold = settings.dedup_auto_merge_threshold
            if suggest_threshold is None:
                suggest_threshold = settings.dedup_suggest_threshold

        report = MigrationReport()
        async for row in iter_accounts():
            report.total_rows += 1
            name = (row.name or "").strip()
            if not name:
                report.errors.append(f"odata row {report.total_rows}: missing name")
                continue
            norm = normalize_name(name)

            sim_result = await self.session.execute(
                text(
                    """
                    SELECT id, name, normalized_name,
                           similarity(normalized_name, :norm) AS sim
                    FROM accounts
                    WHERE org_id = :org_id
                      AND is_deleted = FALSE
                      AND similarity(normalized_name, :norm) >= :suggest_th
                    ORDER BY sim DESC
                    LIMIT 5
                    """
                ),
                {"norm": norm, "org_id": self.org_id, "suggest_th": suggest_threshold},
            )
            matches = list(sim_result.mappings().fetchall())
            if matches and matches[0]["sim"] >= auto_merge_threshold:
                report.accounts_dedup_skipped += 1
                continue
            if matches:
                report.dedup_queue.append(
                    DedupCandidate(
                        incoming_name=name,
                        incoming_row={"name": name,
                                       "domain": row.websiteurl or "",
                                       "country": row.address1_country or "",
                                       "dynamics_id": row.accountid},
                        matches=[
                            {
                                "id": str(m["id"]), "name": m["name"],
                                "normalized_name": m["normalized_name"],
                                "similarity": float(m["sim"]),
                            }
                            for m in matches
                        ],
                    )
                )
                continue
            account = Account(
                org_id=self.org_id, name=name, normalized_name=norm,
                domain=row.websiteurl,
                country=canonical_country(row.address1_country),
                region_id=region_id, account_status=AccountStatus.PROSPECT,
                owner_user_id=self.actor.user_id,
            )
            apply_source_created(account, parse_source_created(row.createdon))
            self.session.add(account)
            await self.session.flush()
            await self.write_audit(
                action="account.created_via_odata_migration",
                entity_type="accounts", entity_id=account.id,
                context={"source": "d365_odata",
                         "dynamics_id": row.accountid, "name": name},
            )
            report.accounts_created += 1

        self._finalize_one_time_pull(run, report)
        await self.write_audit(
            action="migration.accounts_odata_processed",
            entity_type="organizations", entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.accounts_created,
                "auto_merged": report.accounts_dedup_skipped,
                "queue_size": len(report.dedup_queue),
                "errors": len(report.errors),
            },
        )
        return report

    async def ingest_contacts_odata(
        self, *, default_account_id: uuid.UUID | None = None
    ) -> MigrationReport:
        from src.integrations.dynamics_odata import iter_contacts

        self.require_role("sales_ops", "org_admin", "super_admin")
        if default_account_id is not None:
            await self.assert_account_visible(default_account_id)
        run = await self._claim_pull("contacts")

        report = MigrationReport()
        async for row in iter_contacts():
            report.total_rows += 1
            email = clean_email(row.emailaddress1)
            if not email:
                report.errors.append(
                    f"odata row {report.total_rows}: missing or invalid email"
                )
                continue

            exists = (
                await self.session.execute(
                    select(Contact.id)
                    .where(Contact.org_id == self.org_id)
                    .where(func.lower(Contact.email) == email.lower())
                    .limit(1)
                )
            ).first()
            if exists:
                report.contacts_dedup_skipped += 1
                continue

            account_id = (
                await self._resolve_account_id(row.account_name)
                if row.account_name else None
            )
            if account_id is None:
                account_id = default_account_id
            if account_id is None and row.account_name:
                report.errors.append(
                    f"odata row {report.total_rows}: account "
                    f"{row.account_name!r} not found — import accounts first"
                )
                continue

            first = (row.firstname or "").strip()
            last = (row.lastname or "").strip()
            if not first and not last:
                derived = name_from_email(email)
                if derived is not None:
                    first, last = derived

            contact = Contact(
                org_id=self.org_id,
                account_id=account_id,
                first_name=first or "Unknown",
                last_name=last or ("" if first else "Contact"),
                email=email,
                phone=row.telephone1,
                title=row.jobtitle,
                owner_user_id=self.actor.user_id,
            )
            apply_source_created(contact, parse_source_created(row.createdon))
            self.session.add(contact)
            await self.session.flush()
            await self.write_audit(
                action="contact.created_via_odata_migration",
                entity_type="contacts",
                entity_id=contact.id,
                context={"source": "d365_odata",
                         "dynamics_id": row.contactid, "email": email},
            )
            report.contacts_created += 1

        self._finalize_one_time_pull(run, report)
        await self.write_audit(
            action="migration.contacts_odata_processed",
            entity_type="organizations", entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.contacts_created,
                "skipped_existing": report.contacts_dedup_skipped,
                "errors": len(report.errors),
            },
        )
        return report

    async def _get_or_create_migration_lead_source(self) -> None:
        from src.models.lead_source import LeadSource

        source = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == "dynamics_migration")
            )
        ).scalar_one_or_none()
        if source is None:
            self.session.add(LeadSource(
                org_id=self.org_id,
                code="dynamics_migration",
                label="Dynamics migration",
                is_system=False,
            ))
            await self.session.flush()

    async def _import_one_lead(
        self,
        *,
        lead_svc,
        report: MigrationReport,
        row_label: str,
        region_id: uuid.UUID,
        subject: str | None,
        first_name: str | None,
        last_name: str | None,
        company: str | None,
        email: str | None,
        phone: str | None,
        title: str | None,
        source_record_id: str | None,
        audit_action: str,
        audit_source: str,
        source_created: datetime | None = None,
        owner_email: str | None = None,
        owner_name: str | None = None,
        estimated_value: object = None,
        currency: str | None = None,
    ) -> None:
        from src.models.lead import Lead

        if source_record_id:
            already = (
                await self.session.execute(
                    select(Lead.id)
                    .where(Lead.org_id == self.org_id)
                    .where(Lead.source_system == "dynamics")
                    .where(Lead.source_record_id == source_record_id)
                    .limit(1)
                )
            ).first()
            if already:
                report.leads_dedup_skipped += 1
                return

        company = (company or "").strip()
        person = f"{(first_name or '').strip()} {(last_name or '').strip()}".strip()
        given = (subject or "").strip()
        if given:
            subject = f"{given} {person}".strip() if person else given
            subject = subject[:500].strip()
        else:
            subject = (
                f"Lead — {company or person}" if (company or person) else ""
            )
        if not subject:
            report.errors.append(
                f"{row_label}: no subject, company, or person name — "
                "nothing to anchor a lead on"
            )
            return

        account_id = (
            await self._resolve_account_id(company) if company else None
        )

        try:
            lead = await lead_svc.create(
                subject=subject,
                source_channel="dynamics_migration",
                region_id=region_id,
                account_id=account_id,
                contact_first_name=(first_name or None),
                contact_last_name=(last_name or None),
                contact_email=clean_email(email),
                contact_phone=(phone or None),
                contact_title=(title or None),
                company_name=None if account_id else (company or None),
                estimated_value=parse_money(estimated_value),
                currency=(currency or None),
            )
        except Exception as exc:
            report.errors.append(f"{row_label}: {str(exc)[:160]}")
            return

        apply_source_created(lead, source_created)

        owner_id = await self._owner_for_row(
            {"owner_email": owner_email, "owner_name": owner_name}, report
        )
        if owner_id is not None:
            lead.owner_user_id = owner_id
        if source_record_id:
            lead.source_system = "dynamics"
            lead.source_record_id = source_record_id
        await self.session.flush()
        await self.write_audit(
            action=audit_action,
            entity_type="leads",
            entity_id=lead.id,
            context={
                "source": audit_source,
                "dynamics_id": source_record_id,
                "subject": subject,
                "branch": "existing_account" if account_id else "net_new_company",
            },
        )
        report.leads_created += 1

    async def ingest_leads_odata(
        self, *, region_id: uuid.UUID
    ) -> MigrationReport:
        from src.integrations.dynamics_odata import iter_leads
        from src.services.lead_service import LeadService

        self.require_role("sales_ops", "org_admin", "super_admin")
        run = await self._claim_pull("leads")
        await self._get_or_create_migration_lead_source()

        report = MigrationReport()
        lead_svc = LeadService(self.session, self.actor)

        async for row in iter_leads():
            report.total_rows += 1
            await self._import_one_lead(
                lead_svc=lead_svc,
                report=report,
                row_label=f"odata row {report.total_rows}",
                region_id=region_id,
                subject=row.subject,
                first_name=row.firstname,
                last_name=row.lastname,
                company=row.companyname,
                email=row.emailaddress1,
                phone=row.telephone1,
                title=row.jobtitle,
                source_record_id=row.leadid,
                audit_action="lead.created_via_odata_migration",
                audit_source="d365_odata",
                source_created=parse_source_created(row.createdon),
                owner_email=None,
                owner_name=None,
                estimated_value=None,
                currency=None,
            )

        self._finalize_one_time_pull(run, report)
        await self.write_audit(
            action="migration.leads_odata_processed",
            entity_type="organizations", entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.leads_created,
                "skipped_existing": report.leads_dedup_skipped,
                "errors": len(report.errors),
            },
        )
        return report

    async def ingest_leads_csv(
        self, *, csv_text: str, region_id: uuid.UUID
    ) -> MigrationReport:
        from src.services.lead_service import LeadService

        self.require_role("sales_ops", "org_admin", "super_admin")
        await self._get_or_create_migration_lead_source()

        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))
        lead_svc = LeadService(self.session, self.actor)

        def _g(row: dict, *keys: str) -> str:
            for key in keys:
                for variant in (key, key.title(), key.upper(), key.capitalize()):
                    if row.get(variant):
                        return str(row[variant]).strip()
            return ""

        for row in reader:
            report.total_rows += 1
            await self._import_one_lead(
                lead_svc=lead_svc,
                report=report,
                row_label=f"row {report.total_rows}",
                region_id=region_id,
                subject=_g(row, "subject"),
                first_name=_g(row, "first_name"),
                last_name=_g(row, "last_name"),
                company=_g(row, "company"),
                email=_g(row, "email"),
                phone=_g(row, "phone"),
                title=_g(row, "title"),
                source_record_id=_g(row, "source_record_id") or None,
                audit_action="lead.created_via_migration",
                audit_source="d365_csv",
                source_created=source_created_from_row(dict(row)),
                owner_email=_g(row, "owner_email"),
                owner_name=_g(row, "owner_name"),
                estimated_value=_g(row, "estimated_value", "budget", "budgetamount"),
                currency=_g(row, "currency"),
            )

        await self.write_audit(
            action="migration.leads_csv_processed",
            entity_type="organizations", entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.leads_created,
                "skipped_existing": report.leads_dedup_skipped,
                "errors": len(report.errors),
            },
        )
        return report

    async def ingest_opportunities_odata(
        self,
        *,
        region_id: uuid.UUID,
        default_service_offering_id: uuid.UUID | None = None,
    ) -> MigrationReport:
        from datetime import UTC, date, datetime
        from decimal import Decimal, InvalidOperation

        from src.integrations.dynamics_odata import iter_opportunities
        from src.models.opportunity import CloseOutcome, Opportunity, OppStage
        from src.services.opportunity_service import OpportunityService

        self.require_role("sales_ops", "org_admin", "super_admin")
        run = await self._claim_pull("opportunities")

        report = MigrationReport()
        opp_svc = OpportunityService(self.session, self.actor)

        async for row in iter_opportunities():
            report.total_rows += 1
            if not (row.name or "").strip() or not (row.account_name or "").strip():
                report.errors.append(
                    f"odata row {report.total_rows}: missing name or account"
                )
                continue

            already = (
                await self.session.execute(
                    select(Opportunity.id)
                    .where(Opportunity.org_id == self.org_id)
                    .where(Opportunity.source_system == "dynamics")
                    .where(Opportunity.source_record_id == row.opportunityid)
                    .limit(1)
                )
            ).first()
            if already:
                report.opportunities_dedup_skipped += 1
                continue

            account_id = await self._resolve_account_id(row.account_name)
            if account_id is None:
                report.errors.append(
                    f"odata row {report.total_rows}: account "
                    f"{row.account_name!r} not found — import accounts first"
                )
                continue

            offering_id = await self._resolve_service_offering_id(
                None, default_service_offering_id
            )

            try:
                amount = (
                    Decimal(str(row.estimatedvalue))
                    if row.estimatedvalue is not None else None
                )
            except (InvalidOperation, ValueError):
                amount = None
            probability = max(0, min(100, int(row.closeprobability or 0)))

            cd_str = row.actualclosedate or row.estimatedclosedate
            close_dt: date | None = None
            if cd_str:
                try:
                    close_dt = date.fromisoformat(str(cd_str)[:10])
                except ValueError:
                    close_dt = None

            try:
                opp = await opp_svc.create(
                    name=row.name.strip(),
                    account_id=account_id,
                    service_offering_id=offering_id,
                    region_id=region_id,
                    tcv_currency=(row.currency or "USD")[:3].upper(),
                    tcv_amount=amount,
                    expected_close_date=close_dt,
                    probability_pct=probability,
                )
            except Exception as exc:
                report.errors.append(f"odata row {report.total_rows}: {str(exc)[:160]}")
                continue

            opp.source_system = "dynamics"
            opp.source_record_id = row.opportunityid
            apply_source_created(opp, parse_source_created(row.createdon))

            stage_code = ODATA_SALESSTAGE_REMAP.get(row.salesstage)
            if stage_code in {s.value for s in OppStage}:
                opp.stage = OppStage(stage_code)
                opp.stage_changed_at = datetime.now(UTC)

            outcome = ODATA_STATECODE_REMAP.get(row.statecode or 0)
            if outcome in ("won", "lost"):
                opp.close_outcome = CloseOutcome(outcome)
                opp.close_outcome_at = (
                    datetime.combine(close_dt, datetime.min.time(), tzinfo=UTC)
                    if close_dt else datetime.now(UTC)
                )

            await self.session.flush()
            await self.write_audit(
                action="opportunity.created_via_odata_migration",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "source": "d365_odata",
                    "dynamics_id": row.opportunityid,
                    "name": row.name,
                    "account": row.account_name,
                    "stage": opp.stage.value,
                    "close_outcome": (
                        opp.close_outcome.value if opp.close_outcome else None
                    ),
                },
            )
            report.opportunities_created += 1

        self._finalize_one_time_pull(run, report)
        await self.write_audit(
            action="migration.opportunities_odata_processed",
            entity_type="organizations", entity_id=self.org_id,
            context={
                "total_rows": report.total_rows,
                "created": report.opportunities_created,
                "skipped_existing": report.opportunities_dedup_skipped,
                "errors": len(report.errors),
            },
        )
        return report

    async def reconciliation_report(self) -> dict[str, int]:
        from sqlalchemy import func

        from src.models.account import Account
        from src.models.contact import Contact
        from src.models.lead import Lead
        from src.models.opportunity import Opportunity

        counts = {}
        for label, model in (
            ("accounts", Account), ("contacts", Contact),
            ("leads", Lead), ("opportunities", Opportunity),
        ):
            res = await self.session.execute(
                select(func.count(model.id))
                .where(model.org_id == self.org_id)
                .where(model.is_deleted.is_(False))
            )
            counts[label] = int(res.scalar_one() or 0)
        return counts
