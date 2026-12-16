"""Dynamics 365 → StaffMind ingester (CSV path).

Spec: §05.21 data-migration-dynamics365, FR-DM-01..04.
Phase 0: CSV parser + dedup queue + stage remap + reconciliation.
Phase 1 will add OData connector + webhook resume.
"""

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


# D365 stage remap — FR-DM-03.
STAGE_REMAP = {
    "Qualify": "qualifying",
    "Develop": "developing",
    "Propose": "proposing",
    "Close": "closing",
    # D365 outcome states map onto our close_outcome
    "Won": "won",
    "Lost": "lost",
}

# D365 opportunity statuscode → our CloseOutcome (open stays open).
STATUS_REMAP = {
    "won": "won",
    "lost": "lost",
    "canceled": "lost",
    "cancelled": "lost",
}

# OData `salesstage` (int) → our governed stage codes.
ODATA_SALESSTAGE_REMAP = {
    0: "qualifying",   # Qualify
    1: "developing",   # Develop
    2: "proposing",    # Propose
    3: "closing",      # Close
}

# OData `statecode` → close outcome (0 = open stays open).
ODATA_STATECODE_REMAP = {1: "won", 2: "lost"}

# One plausible address: exactly one @, no whitespace, dotted domain.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(raw: str | None) -> str | None:
    """Normalize a D365 email field to ONE valid address or None.

    Dynamics lets emailaddress1 carry junk — comma/semicolon-separated
    lists, stray spaces. Downstream schemas validate EmailStr, so an
    unclean value stored today is a 500 on every list render tomorrow
    (2026-08-04: a lead with "a@x.com, b@x.com" broke /leads). Policy:
    take the FIRST address of a list (the extras were secondary), and if
    what remains still isn't one plausible address, return None — the
    importer records an error/absence rather than storing junk."""
    if not raw:
        return None
    first = re.split(r"[,;]", raw)[0].strip()
    return first if _EMAIL_RE.match(first) else None


def name_from_email(email: str) -> tuple[str, str] | None:
    """A first/last name from the part of an address before the @, or None.

    The org's instruction (2026-08-20): "mark.solterbeck@tcatelizabethton.edu →
    use mark.solterbeck as contact name". The importer previously stored
    "Unknown Contact" for a nameless row, which is worse than useless — a list
    of forty identical "Unknown Contact" entries can't be worked or searched.

    `mark.solterbeck`  -> ("Mark", "Solterbeck")
    `msoliman`         -> ("Msoliman", "")      (one token; nothing to split)
    `info`, `postmaster`, `no-reply` -> None    (role addresses, not people)

    Returns None when the local-part cannot plausibly be a person, so the
    caller keeps its own fallback rather than inventing "Info Contact".
    """
    local = (email or "").split("@")[0].strip().lower()
    if not local:
        return None
    # Role/system addresses: a mailbox, not a human. Naming a contact
    # "Postmaster" pollutes the book with things nobody can call.
    if local in _ROLE_LOCALPARTS:
        return None
    # A plus-tag is routing, not identity: `jane.doe+staffmind@` is Jane Doe, and
    # splitting on the + would have made her surname "Doe StaffMind".
    local = local.split("+", 1)[0]
    # Trailing digits are noise from address collisions (jsmith2, chethanp.2015).
    parts = [p for p in re.split(r"[._\-]+", local) if p and not p.isdigit()]
    if not parts:
        return None
    words = [p.capitalize() for p in parts]
    if len(words) == 1:
        return words[0], ""
    # More than two tokens: first token is the given name, the rest the family
    # name ("mary.jane.watson" -> "Mary" / "Jane Watson").
    return words[0], " ".join(words[1:])


#: Local-parts that name a function rather than a person.
_ROLE_LOCALPARTS = frozenset({
    "info", "sales", "support", "admin", "administrator", "postmaster",
    "noreply", "no-reply", "donotreply", "contact", "hello", "help",
    "webmaster", "office", "team", "mail", "enquiries", "inquiries",
    "marketing", "billing", "accounts", "hr", "careers", "jobs", "privacy",
    "security", "abuse", "root",
})


def relaxed_account_name(name: str) -> str:
    """A name reduced to letters, digits and single spaces, for LAST-RESORT
    matching when the exact normalized name misses.

    Real exports disagree with a StaffMind about punctuation, not about identity:

        "Mr Cooper"                     vs  "Mr. Cooper"
        "American Bureau of shipping"   vs  "American Bureau of Shipping (ABS)"

    Both pairs are one company. `normalize_name` (mirrored by the SQL
    `pinacca_normalize_name` and stored on `accounts.normalized_name`) peels
    corporate suffixes and lowercases but deliberately keeps punctuation, and
    that stored column is what dedup depends on — so this relaxation lives
    HERE, as an additional attempt, rather than changing what "normalized"
    means for the whole product.

    A trailing parenthetical is dropped because it is almost always an
    abbreviation or qualifier of the same name ("(ABS)", "(HLS)"). That makes
    the match looser, which is why `_resolve_account_id` accepts a relaxed hit
    only when EXACTLY ONE account matches — see there.
    """
    base = normalize_name(name)
    base = re.sub(r"\s*\([^)]*\)\s*$", "", base)
    # A hyphen or slash JOINS words that are just as often written apart
    # ("Oil-Dri" / "Oil Dri", "Coca-Cola" / "Coca Cola"), so it becomes a
    # space. Deleting it instead produced "oildri", which then failed to match
    # the spaced spelling — the exact class of miss this function exists to fix.
    base = re.sub(r"[-/]+", " ", base)
    # Everything else non-alphanumeric is inline noise: "Mr." , "L'Oreal",
    # "AT&T". Removing it outright keeps those names contiguous.
    base = re.sub(r"[^a-z0-9 ]+", "", base)
    return re.sub(r"\s+", " ", base).strip()


def parse_money(raw: object) -> "Decimal | None":
    """A money value from a CSV cell, or None.

    Tolerant of what a spreadsheet round-trip does to numbers — thousands
    separators, a currency symbol, stray spaces, a trailing ".00" — because a
    file that has been opened in Excel on the way here is the normal case, not
    the exception. "$150,000.00" is a hundred and fifty thousand, and refusing
    it silently blanks a lead's budget.

    Junk returns None rather than raising: a record with an unreadable amount is
    still a record worth importing, and the alternative is losing the row over a
    field the seller can retype in seconds.
    """
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    # Drop currency symbols/codes and thousands separators; keep sign + point.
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
    #: D365 owners that are not users of this StaffMind, and how many records named
    #: them. NOT an error — the record still imports — but it must be visible,
    #: because the alternative is a book that looks correctly assigned and
    #: isn't. {"Jane Doe <jane@x.com>": 12}
    owner_unmatched: dict[str, int] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return not self.errors


# Import provenance moved to `import_provenance` (2026-09-09) when the bulk
# importer needed the same rules — one implementation, two callers (rule 12).
# Re-exported here because this module's own code and its tombstone tests
# import these names, and a move is not a good enough reason to break them.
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
    """Iron Rule 4: every read filters self.org_id. CSV writes go through
    AccountService for dedup + audit (we don't bypass).

    REPEATABLE PULLS (amended 2026-08-20 at the org's request — "whenever they
    want they can pull using Run pull"). Every `ingest_*_odata` method claims a
    `migration_runs` row at the START of the pull, but a COMPLETED run no longer
    blocks a re-run: duplicates are prevented per ROW, not by rationing the
    button (see `MigrationRun` for the four idempotency mechanisms). A partial
    unique index over in-flight runs still makes two SIMULTANEOUS pulls of one
    entity a database-level impossibility, and a pull that fails mid-stream
    rolls back its claim with everything it created.

    Still a button, never a schedule (006-INTEGRATIONS §6 in spirit): nothing
    subscribes to this, and `tests/test_dynamics_read_only.py` asserts only the
    migration service and its router can reach the connector at all.
    """

    async def _claim_pull(self, entity: str) -> "MigrationRun":
        """Claim a pull slot for `entity`, inside the current transaction.

        REPEATABLE since 2026-08-20 ("whenever they want they can pull using Run
        pull"). A previous COMPLETED run no longer blocks anything: the pull
        re-reads Dynamics and per-row idempotency skips what is already here
        (see `MigrationRun`'s docstring for the four mechanisms).

        What is still refused is a CONCURRENT pull of the same entity. Two
        people pressing Run pull together would read the same rows twice and
        race each other's dedup checks — the partial unique index over in-flight
        runs makes the second one fail in the DATABASE rather than depending on
        this Python check winning the race.
        """
        from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

        run = MigrationRun(
            org_id=self.org_id,
            connector=ODATA_CONNECTOR,
            entity=entity,
            run_by_user_id=self.actor.user_id,
        )
        # SAVEPOINT, not a bare try/except. A unique-violation aborts the whole
        # transaction, so catching the exception is not enough on its own — the
        # session would be left unusable and everything after the 409 (an audit
        # row, a useful response body) would fail with PendingRollbackError.
        # `commit_job` documents the same lesson for per-row imports.
        try:
            async with self.session.begin_nested():
                self.session.add(run)
                await self.session.flush()
        except IntegrityError as exc:
            # The ONLY thing the index can reject: an unfinished run for this
            # entity. Say that, rather than the old "already ran" — a user
            # re-pulling on purpose must not be told the feature is one-time.
            raise Conflict(
                f"A Dynamics OData {entity} pull is already running for this "
                "org. Wait for it to finish, then run it again."
            ) from exc
        return run

    async def last_pull(self, entity: str):
        """The most recent COMPLETED pull for this entity, or None.

        Read by the migration status surface so the UI can say "last pulled on
        <date>, N created" instead of the old binary "slot consumed".
        """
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
        """Parse CSV; for each row attempt dedup; if similarity ≥
        auto_merge_threshold, skip; if suggest_threshold ≤ sim < auto_merge,
        add to queue; else create.

        Thresholds default from `org_settings` (NFR-11 configurable).
        Pass explicit floats for one-off override (e.g. test fixtures).
        """
        self.require_role("sales_ops", "org_admin", "super_admin")

        # M-1, M-2 closure: thresholds come from org_settings.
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

            # No matches → create
            account = Account(
                org_id=self.org_id,
                name=name,
                normalized_name=norm,
                domain=row.get("domain") or row.get("website") or None,
                country=canonical_country(row.get("country")),
                region_id=region_id,
                industry_type_id=await self._resolve_industry_type_id(row.get("industry")),
                account_status=AccountStatus.PROSPECT,
                # The SOURCE's owner, not whoever ran the import. The column is
                # nullable, so an owner the StaffMind does not have leaves the field
                # empty and is counted in `report.owner_unmatched` — visible,
                # rather than a book that looks correctly assigned and isn't.
                owner_user_id=await self._owner_for_row(dict(row), report),
            )
            # Backdate to the SOURCE's creation stamp before the insert, so the
            # row lands with its real age rather than being corrected later.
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
        action: str,  # 'merge' | 'create_new' | 'skip'
        target_account_id: uuid.UUID | None,
        incoming_row: dict[str, str],
        region_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """Apply a data-steward decision on a queued dedup candidate."""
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
            # For Phase 0, "merge" simply records that we accepted the existing
            # record as canonical. Phase 1 will transfer children + properties.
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
        """CSV must include `email`. An optional `account` column names the
        contact's account, matched to an existing account by normalized name
        (import accounts first).

        Account resolution per row: `account` column → `default_account_id` →
        UNPARENTED (0065). A NAMED account we don't hold is still an error —
        the source told us the company, so dropping that fact would be a lie of
        omission — but a row with NO company becomes a contact with no account
        rather than a refusal. The Dynamics book had 1,648 such people (event
        scans, cold lists) and refusing them lost every one.

        A nameless row takes its name from the email local-part
        (`mark.solterbeck@…` → Mark Solterbeck) instead of "Unknown Contact";
        role addresses (info@, postmaster@) keep the fallback, since they name a
        mailbox and not a person.

        A contact whose email already exists in the org is skipped, not
        duplicated — re-import is idempotent."""
        self.require_role("sales_ops", "org_admin", "super_admin")
        if default_account_id is not None:
            # Shared Iron-Rule-4 guard (rule 6) — org + region + partner.
            await self.assert_account_visible(default_account_id)
        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))

        for row in reader:
            report.total_rows += 1
            raw_email = (row.get("email") or row.get("Email") or "").strip()
            email = clean_email(raw_email) if raw_email else None
            if raw_email and email is None:
                # An address was given and it is junk — that is a data error
                # worth reporting, not a contact to file under "no email".
                report.errors.append(
                    f"row {report.total_rows}: invalid email {raw_email[:60]!r}"
                )
                continue
            # email may now be None (0066): 305 migrated people have a name and a
            # job but no address. Refusing them lost every one.

            account_name = (row.get("account") or row.get("Account") or "").strip()
            account_id = (
                await self._resolve_account_id(account_name)
                if account_name else None
            )
            if account_id is None:
                account_id = default_account_id
            if account_id is None and account_name:
                # A NAMED account that we don't have is still an error: the
                # source knows the company, so silently unparenting the contact
                # would lose a fact we were given. Import accounts first.
                report.errors.append(
                    f"row {report.total_rows}: account {account_name!r} not found"
                )
                continue
            # account_id may now be None — an UNPARENTED contact (0065). The
            # source simply has no company for this person, and refusing the row
            # loses a real contact. Manual creation still demands an account.

            first = (row.get("first_name") or row.get("FirstName") or "").strip()
            last = (row.get("last_name") or row.get("LastName") or "").strip()
            if not first and not last:
                # Nothing to call them by: derive it from the address rather
                # than storing another "Unknown Contact".
                derived = name_from_email(email)
                if derived is not None:
                    first, last = derived
            first = first or "Unknown"
            last = last or ("" if first != "Unknown" else "Contact")

            if email is None and first == "Unknown" and last == "Contact":
                # No address, no name, nothing derivable: there is no person
                # here to import, only an empty row. Say so rather than filing
                # an "Unknown Contact" that nobody can identify or clean up.
                report.errors.append(
                    f"row {report.total_rows}: no email and no name — nothing to import"
                )
                continue

            # ── idempotency ──────────────────────────────────────────────
            # Email is the strong key and stays the primary one. Without it
            # (0066) fall back to name + account, which is weaker — two real
            # "John Smith" at one account collapse into one — but infinitely
            # better than re-creating 305 people on every run. The exact fix is
            # a `source_record_id` on contacts, as leads and opportunities got
            # in 0055; the extract would need to carry `contactid`.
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
                # The SOURCE's owner, not whoever ran the import. Unresolvable
                # ⇒ left empty (the column allows it) and counted in the report,
                # which is honest; stamping the importer would look assigned.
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
        """The record's owner from the source, or None if it cannot be resolved.

        Uses the SHARED resolver on `TenantScopedService` (rule 12) — the same
        one the spreadsheet importer uses, with its email-wins rule and its
        refusal to pick between namesakes.

        Why this exists: every migrated record used to be stamped with the
        importing admin, so 732 leads arrived owned by "Local Admin". That is
        exactly what `convert_lead` forbids for the whole codebase — "the
        converting actor ... must never silently become the owner" — because
        every ranked queue, quota roll-up and notification then follows the wrong
        person.

        An owner the StaffMind does not have is RECORDED, not raised: refusing the row
        would lose a real record over a user account that may never exist here
        (a leaver, a team-owned record). The caller decides what to do with
        None — leave the field empty where the column allows it, or fall back to
        the importing user where it does not.
        """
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
        """Match a source account name to one we hold, or None.

        Two attempts, strict first:

        1. EXACT `normalized_name` — suffix-peeled and lowercased, the same key
           dedup uses.
        2. RELAXED (`relaxed_account_name`) — punctuation and a trailing
           parenthetical also removed, so "Mr Cooper" finds "Mr. Cooper" and
           "American Bureau of shipping" finds "American Bureau of Shipping
           (ABS)". Accepted ONLY when exactly one account matches.

        The exactly-one rule is the whole safety of step 2. Relaxation is lossy:
        "Acme (US)" and "Acme (UK)" both reduce to "acme", and picking either
        would file a contact under the wrong company — quietly, and in a way
        nobody would find later. Two or more candidates is therefore a refusal,
        not a coin toss, and the candidates are logged so a human can fix the
        data rather than guess at what happened.

        Never creates an account: imports run accounts-first, so a genuine miss
        is an honest error.
        """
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
        # Relax the stored column the same way, in SQL: drop a trailing
        # parenthetical, then anything that is not a letter, digit or space.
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
                .limit(3)  # 2 is enough to prove ambiguity; 3 gives a better log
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
        """Industry resolution for a migrated account — the shared find-or-create
        (UAT fix 2026-08-25). Thin wrapper so the two Account construction sites
        below stay readable; the policy itself lives in ONE place."""
        from src.services.industry_type_resolver import resolve_industry_type_id

        return await resolve_industry_type_id(self.session, named)

    async def _resolve_service_offering_id(
        self, row_offering: str | None, default_id: uuid.UUID | None
    ) -> uuid.UUID:
        """Offering resolution, most-specific first: a named offering in the
        CSV row → the caller's default → a find-or-create 'Migrated —
        Unspecified' offering (so the import needs no mapping to succeed)."""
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
        # Find-or-create the fallback offering (idempotent per org).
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
        """Import D365 opportunities from a CSV export (FR-DM, F-07 closure).

        Columns (case-insensitive): `name`, `account` (required — matched to
        an existing account by normalized name); optional `amount`/
        `estimated_value`, `currency`, `stage` (D365 Qualify/Develop/Propose/
        Close), `status` (Open/Won/Lost), `probability`, `close_date`,
        `service_offering`.

        Each opp is created through OpportunityService.create (validation +
        short_id + FK guards), then the historical `stage` is remapped onto
        our governed stage machine and, for closed deals, `close_outcome` is
        set DIRECTLY under migration authority — importing existing state, not
        routing a live transition through close_won (that would fire BoB / CS
        side-effects meant for real-time wins). BoB/Actuals for imported wins
        come from the Delivery/PMO feeds, as designed.
        """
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

            # Optional source-key idempotency (0055): a row carrying
            # source_record_id is skipped if already imported — re-import
            # of the same export never duplicates pipeline.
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

            # amount + currency
            # One parser for both paths (rule 12) — it also handles the
            # "$150,000.00" shapes an Excel round-trip introduces, which the
            # previous inline `Decimal(...)` turned into None.
            amount = parse_money(_g(row, "amount", "estimated_value", "tcv"))
            currency = (_g(row, "currency") or "USD")[:3].upper()

            # probability
            prob_str = _g(row, "probability")
            try:
                probability = max(0, min(100, int(float(prob_str)))) if prob_str else 0
            except (ValueError, TypeError):
                probability = 0

            # close date (optional). Timezone normalization (User Timezone
            # Capability): a close date is a CALENDAR date (Bucket B) — parsed
            # and stored as-is, never tz-shifted. Derived INSTANTS below
            # (close_outcome_at) are anchored to UTC midnight of that day: a
            # migrated deal carries no source timezone, so UTC is the honest,
            # canonical anchor (never a guessed local zone).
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
                    # The SOURCE's owner. `create` defaults to the acting user,
                    # which for a migration is the admin running it — that is
                    # how 483 opportunities arrived owned by "Local Admin".
                    # None keeps that default, and is counted in the report.
                    owner_user_id=await self._owner_for_row(dict(row), report),
                )
            except Exception as exc:  # per-row: record + continue, never abort
                report.errors.append(f"row {report.total_rows}: {str(exc)[:160]}")
                continue

            if source_record_id:
                opp.source_system = "dynamics"
                opp.source_record_id = source_record_id

            # Backdated under migration authority — an imported deal must carry
            # the age it really has, or every "created this quarter" reading of
            # the pipeline is wrong.
            apply_source_created(opp, source_created_from_row(dict(row)))

            # Remap the historical stage onto our governed machine.
            stage_code = STAGE_REMAP.get(_g(row, "stage"))
            if stage_code in {s.value for s in OppStage}:
                opp.stage = OppStage(stage_code)
                opp.stage_changed_at = datetime.now(UTC)

            # Historical close outcome (set directly — migration authority).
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
        """OData connector — P0-M-5 closure. Streams Dynamics accounts via
        the OData adapter and routes each row through the same dedup +
        create path as the CSV ingester. Iron Rule 8 — DegradedMode on
        any connector failure. ONE-TIME: refused with 409 once a pull has
        running for this org (see _claim_pull) — a completed pull no
        longer blocks a re-run.
        """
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
                # OData: `iter_accounts` does not $select the owner yet — see dynamics_odata.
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
        """Live pull of Dynamics contacts (one-time). Each contact links to
        the StaffMind account matching its D365 parent account by normalized name
        — pull accounts FIRST. An unresolvable parent falls back to
        `default_account_id` when given, else the row is an honest error
        (never a guessed account). Contacts already in the org (same email)
        are skipped, not duplicated."""
        from src.integrations.dynamics_odata import iter_contacts

        self.require_role("sales_ops", "org_admin", "super_admin")
        if default_account_id is not None:
            # Shared Iron-Rule-4 guard (rule 6) — org + region + partner.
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
                # A NAMED parent we don't hold stays an error — the source gave
                # us the company, so unparenting would discard a known fact.
                report.errors.append(
                    f"odata row {report.total_rows}: account "
                    f"{row.account_name!r} not found — import accounts first"
                )
                continue
            # No company at all ⇒ UNPARENTED (0065), same rule as the CSV path.
            # One policy, both doors: a live pull must not refuse the people a
            # CSV import accepts.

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
                # OData: `iter_contacts` does not $select the owner yet — see dynamics_odata.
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
        """Find-or-create the 'dynamics_migration' LeadSource — the
        create_from_email precedent: a real lead never bounces off catalog
        config, but always lands under a registered, reportable channel."""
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
        """ONE lead import brain shared by the OData and CSV paths (rule 12).

        Whole-scenario discipline (rule 14): a lead is EITHER against an
        existing account OR a net-new company — if the company matches a StaffMind
        account by normalized name the lead lands on that account; otherwise
        it is a net-new-company lead with the typed person; a lead with no
        company and no matching account is an honest error. Source keys
        (0055) make re-import idempotent at the database."""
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
            # A D365 "subject" is a TOPIC, not an identifier: 151 leads are
            # called "AI", 64 "Microservices", 61 "Imagine23 Booth List". Our
            # lead names are unique org-wide (LeadService._assert_subject_unique,
            # added 2026-08-12 so the list can't show two identical rows), so
            # only the first of each topic could ever import — 476 leads were
            # refused on that alone.
            #
            # Resolution (org, 2026-08-21): name the lead for the topic AND the
            # person — "AI" + Patti Kolodziejczyk -> "AI Patti Kolodziejczyk".
            # That keeps the topic readable at the front of the list while
            # making each row a distinct, searchable thing.
            #
            # Composed only when a subject was GIVEN. A derived subject already
            # contains the person or company ("Lead — Patti Kolodziejczyk"), so
            # appending the name again would stutter.
            subject = f"{given} {person}".strip() if person else given
            # `leads.subject` is String(500); a topic plus a name never
            # approaches that, but truncate rather than let the DB raise on a
            # pathological source value.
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

        # Exclusive branch: existing account when the company matches by
        # normalized name, else net-new company.
        account_id = (
            await self._resolve_account_id(company) if company else None
        )
        # A lead with NEITHER an account nor a company is UNANCHORED. It used to
        # be an error, because rule 14 makes the capture FORM an exclusive
        # choice — existing account or net-new company, never neither. That is
        # still right for a human typing a lead: they know who they met.
        #
        # It is wrong for migration. 127 leads in the real Dynamics export are
        # badge scans — a person, a job title, sometimes a note ("Att boomi
        # customer"), and no employer ever recorded. Refusing them lost 127 real
        # people the team had actually spoken to. Org decision 2026-08-21: keep
        # the company blank and import them.
        #
        # What it costs, and why nothing silently breaks:
        #   * CONVERSION refuses until someone names the company —
        #     `OpportunityService.convert_lead` already raises Validation asking
        #     for `auto_account_name` when a lead has neither. So an unanchored
        #     lead cannot become a nameless account by accident.
        #   * RESTRICTED PARTNERS never see it (LeadService.list documents that
        #     leads without an account_id are outside their allow-list).
        #   * REGION SCOPE is unaffected — unlike contacts, leads carry their
        #     own `region_id`, so there is no join to inherit scope through.
        #   * The list already OUTER joins accounts, so it is visible, not
        #     imported-and-hidden.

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
                # None, not '': an empty string is a value pretending to be
                # a company name, and it would render as a blank chip in the
                # list rather than an honest absence.
                company_name=None if account_id else (company or None),
                # D365 calls this BUDGET on a lead ("budgetamount"); our field
                # is estimated_value. It was blank on every imported record
                # because the extract never selected it.
                estimated_value=parse_money(estimated_value),
                currency=(currency or None),
            )
        except Exception as exc:  # per-row: record + continue, never abort
            report.errors.append(f"{row_label}: {str(exc)[:160]}")
            return

        # Backdated under migration authority — see `apply_source_created`.
        # Applied after create() so the service's own validation runs first.
        apply_source_created(lead, source_created)

        # OWNER. `LeadService.create` stamps the acting user, which for a
        # migration is the admin running it — that is how 732 leads ended up
        # owned by "Local Admin". `Lead.owner_user_id` is NOT NULL, so an
        # unresolvable owner keeps that fallback (and is counted in the report);
        # a resolvable one is corrected here, after the service's validation.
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
        """Live pull of OPEN Dynamics leads (one-time). Qualified leads
        became opportunities (imported separately) and disqualified leads
        are dead history, so the connector filters `statecode eq 0`.
        Per-row semantics live in `_import_one_lead` (shared with the CSV
        path)."""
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
                # The OData connector does not yet $select the owner — see
                # `dynamics_odata.iter_leads`. Until it does, a live pull keeps
                # the importing user, exactly as the CSV path used to.
                owner_email=None,
                owner_name=None,
                # Same gap as the owner: `dynamics_odata.iter_leads` does not
                # $select budgetamount, so a live pull leaves the value blank.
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
        """Import D365 leads from CSV (the corrections/manual path — NOT
        gated by the one-time ledger). Columns (case-insensitive): `subject`,
        `first_name`, `last_name`, `company`, `email`, `phone`, `title`,
        `source_record_id` (optional — enables DB-level idempotency, 0055).
        Per-row semantics live in `_import_one_lead` (shared with the OData
        path): company → existing account match or net-new branch."""
        from src.services.lead_service import LeadService

        self.require_role("sales_ops", "org_admin", "super_admin")
        await self._get_or_create_migration_lead_source()

        report = MigrationReport()
        reader = csv.DictReader(io.StringIO(csv_text))
        lead_svc = LeadService(self.session, self.actor)

        def _g(row: dict, *keys: str) -> str:
            """First non-empty value among `keys`, trying common header casings.

            Accepts several keys because one field arrives under different
            names across exports — a lead's value is "budgetamount" in the
            Dataverse API, "budget" in a hand-built sheet, "estimated_value" in
            ours. (Widened from a single key to match the opportunity path's
            helper, which already did this.)
            """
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
        """Live pull of Dynamics opportunities (one-time). Mirrors the CSV
        importer's laws: account matched by normalized name (miss = honest
        error), stage remapped onto the governed machine, historical
        close_outcome set DIRECTLY under migration authority (never routed
        through close_won — no live BoB/CS side-effects). Each created opp
        carries source_system='dynamics' + source_record_id=<opportunityid>
        (migration 0055), so idempotency is also a DATABASE guarantee and a
        row that somehow arrived earlier (e.g. via bulk import) is skipped,
        never duplicated."""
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

            # Source-key idempotency probe (belt to the guardrail's braces).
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

            # Close date is a CALENDAR date (Bucket B) — same convention as
            # the CSV path; derived instants anchor to UTC midnight.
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
            except Exception as exc:  # per-row: record + continue, never abort
                report.errors.append(f"odata row {report.total_rows}: {str(exc)[:160]}")
                continue

            opp.source_system = "dynamics"
            opp.source_record_id = row.opportunityid
            apply_source_created(opp, parse_source_created(row.createdon))

            stage_code = ODATA_SALESSTAGE_REMAP.get(row.salesstage)
            if stage_code in {s.value for s in OppStage}:
                opp.stage = OppStage(stage_code)
                opp.stage_changed_at = datetime.now(UTC)

            # Historical close outcome (set directly — migration authority).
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
        """Quick counts post-migration. Used in the Phase-0 exit gate and the
        Settings → D365 Migration panel. All four migrated entities
        (2026-08-04 — was accounts+contacts only)."""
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
