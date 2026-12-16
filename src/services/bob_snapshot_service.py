"""BoB snapshot ingestion — Delivery PMO-owned, StaffMind read-mostly.

Spec: IR-3 BoB-Delivery-owned, §05.09 target-bob-forecast, FR-T-04, FR-T-08.

Iron Rule 3: ONLY the `delivery_pmo_system` role can write
`bob_snapshots`. This service refuses every other actor at the gate.
Every other read goes through `ForecastService` (which is scope-aware).

# SCOPE-EXEMPT: bob_snapshots is system-only write; reads are scoped
# by the user-side ForecastService.quarterly_report which already
# applies region + RP overlay.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select

from src.core.exceptions import PermissionDenied, Validation
from src.core.logging import get_logger
from src.models.service_offering import ServiceOffering
from src.models.target_bob_forecast import BobSnapshot
from src.models.user import User
from src.services.base import TenantScopedService

log = get_logger(__name__)


class BobSnapshotService(TenantScopedService):
    #: Strict — only the Delivery system actor can write via the
    #: integration path. The manual CSV fallback (FR-T-04 V&R operational)
    #: additionally permits admin / org_admin / super_admin so the team
    #: can ingest BoB if Delivery PMO MIS is not ready day-1 of pilot.
    WRITER_ROLE = "delivery_pmo_system"

    #: Roles permitted to perform the manual CSV-upload fallback.
    #: Iron Rule 3 (Book of Business is Delivery-owned): the human Delivery PMO
    #: operator (``delivery_pmo_user``) owns this manual fallback — the Settings
    #: → BoB Upload tab is offered to that role, so the server must accept it too
    #: (previously it 403'd, stranding the very role the tab is for). Still
    #: restricted: every CSV-upload row is stamped ``source_system =
    #: "manual_csv"`` and an audit row identifies the human actor.
    _CSV_UPLOAD_ROLES = (
        "delivery_pmo_system",
        "delivery_pmo_user",
        "admin",
        "org_admin",
        "super_admin",
    )

    #: CSV columns required by upload_csv(). Order is irrelevant — we
    #: read by header name via csv.DictReader.
    _CSV_REQUIRED_COLUMNS = (
        "salesperson_email",
        "service_offering_code",
        "period_start",
        "period_end",
        "bob_amount",
        "currency",
    )

    async def upsert_from_delivery(self) -> dict[str, Any]:
        """Pull the current BoB snapshot from Delivery MIS and upsert
        rows into `bob_snapshots`. Idempotent on
        (org_id, period_start, period_end, salesperson_user_id,
         service_offering_id, source_reference).

        Iron Rule 3 enforced: actor.role must be delivery_pmo_system.
        Iron Rule 8: DegradedMode on Delivery PMO outage propagates."""
        if self.actor.role != self.WRITER_ROLE:
            raise PermissionDenied(
                "Only the Delivery PMO system actor may write bob_snapshots "
                "(Iron Rule 3).",
                details={"actor_role": self.actor.role,
                         "required_role": self.WRITER_ROLE},
            )
        # Org-slug not on actor; we use the org_id alone for the
        # delivery API call (mock path ignores it). In prod, the
        # Delivery MIS keys by tenant via the Authorization token.
        from src.integrations import delivery_pmo
        rows = await delivery_pmo.fetch_bob_snapshot(org_slug=str(self.org_id))
        upserted = 0
        for r in rows:
            existing = (await self.session.execute(
                select(BobSnapshot)
                .where(BobSnapshot.org_id == self.org_id)
                .where(BobSnapshot.period_start == r.period_start)
                .where(BobSnapshot.period_end == r.period_end)
                .where(BobSnapshot.salesperson_user_id == r.salesperson_user_id)
                .where(BobSnapshot.service_offering_id == r.service_offering_id)
                .where(BobSnapshot.source_reference == r.source_reference)
            )).scalar_one_or_none()
            if existing is not None:
                existing.bob_amount = r.bob_amount
                existing.currency = r.currency
                existing.snapshot_at = r.snapshot_at
            else:
                self.session.add(BobSnapshot(
                    org_id=self.org_id,
                    snapshot_at=r.snapshot_at,
                    period_start=r.period_start,
                    period_end=r.period_end,
                    salesperson_user_id=r.salesperson_user_id,
                    service_offering_id=r.service_offering_id,
                    bob_amount=r.bob_amount,
                    currency=r.currency,
                    source_system="delivery_pmo",
                    source_reference=r.source_reference,
                ))
            upserted += 1
        await self.session.flush()
        await self.write_audit(
            action="bob.snapshot_upserted",
            entity_type="bob_snapshots",
            entity_id=None,
            context={"rows": upserted, "source": "delivery_pmo"},
        )
        return {"rows": upserted}

    # ---- FR-T-04 manual CSV-upload fallback --------------------------

    async def upload_csv(
        self,
        csv_bytes: bytes,
        source_reference: str,
    ) -> dict[str, Any]:
        """Manual CSV-upload fallback for the BoB snapshot feed
        (V&R FR-T-04 operational). Lets an admin substitute for the
        Delivery PMO MIS during pilot cutover when the integration
        endpoint is not ready.

        Expected columns (order-independent, header row required)::

            salesperson_email, service_offering_code,
            period_start (ISO YYYY-MM-DD), period_end (ISO YYYY-MM-DD),
            bob_amount (decimal), currency (ISO-4217 3-letter)

        Each row is resolved (email → user_id, code → service_offering_id)
        and passed through the same upsert path used by the integration.
        Rows are stamped ``source_system = "manual_csv"`` and
        ``source_reference = <arg>`` so the audit trail makes the fallback
        visible.

        Returns::

            {
              "rows_processed": N,
              "rows_inserted":  N,
              "rows_updated":   N,
              "errors": [{"row": 3, "message": "..."}, ...],
            }

        Iron Rule 3: role-gated to delivery_pmo_system / admin /
        org_admin / super_admin. Iron Rule 4: every resolution query is
        tenant-scoped via ``self.org_id``.
        """
        if self.actor.role not in self._CSV_UPLOAD_ROLES:
            raise PermissionDenied(
                "Manual BoB CSV upload requires admin / Delivery PMO role "
                "(Iron Rule 3).",
                details={
                    "actor_role": self.actor.role,
                    "required": list(self._CSV_UPLOAD_ROLES),
                },
            )
        if not source_reference or not source_reference.strip():
            raise Validation(
                "source_reference is required (e.g. 'FY2026-Q2-manual').",
            )
        source_reference = source_reference.strip()

        # Decode + parse. Be lenient about UTF-8 BOM but strict about
        # schema — a missing column is a request-level error, not a
        # per-row error.
        text = csv_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        fieldnames = reader.fieldnames or []
        missing = [c for c in self._CSV_REQUIRED_COLUMNS if c not in fieldnames]
        if missing:
            raise Validation(
                f"CSV is missing required columns: {', '.join(missing)}",
                details={"missing_columns": missing, "got": fieldnames},
            )

        # Cheap caches — multiple rows often share the same email /
        # offering code. Cache the (org_id, key) -> id mapping.
        user_cache: dict[str, uuid.UUID | None] = {}
        so_cache: dict[str, uuid.UUID | None] = {}

        rows_processed = 0
        rows_inserted = 0
        rows_updated = 0
        errors: list[dict[str, Any]] = []

        # csv.DictReader counts the header as line 1; the first data row
        # is line 2. We surface this for the FE so users can correlate.
        for line_no, raw_row in enumerate(reader, start=2):
            rows_processed += 1
            try:
                row = self._normalize_csv_row(raw_row)
                user_id = await self._resolve_user_by_email(
                    row["salesperson_email"], cache=user_cache,
                )
                so_id = await self._resolve_offering_by_code(
                    row["service_offering_code"], cache=so_cache,
                )
                outcome = await self._upsert_csv_row(
                    period_start=row["period_start"],
                    period_end=row["period_end"],
                    salesperson_user_id=user_id,
                    service_offering_id=so_id,
                    bob_amount=row["bob_amount"],
                    currency=row["currency"],
                    source_reference=source_reference,
                )
                if outcome == "inserted":
                    rows_inserted += 1
                else:
                    rows_updated += 1
            except (Validation, ValueError, InvalidOperation) as exc:
                errors.append({
                    "row": line_no,
                    "message": (
                        exc.message if isinstance(exc, Validation)
                        else str(exc)
                    ),
                })
                continue

        await self.session.flush()
        await self.write_audit(
            action="bob.snapshot_upserted",
            entity_type="bob_snapshots",
            entity_id=None,
            context={
                "source": "manual_csv",
                "source_reference": source_reference,
                "rows_processed": rows_processed,
                "rows_inserted": rows_inserted,
                "rows_updated": rows_updated,
                "errors": len(errors),
            },
        )
        return {
            "rows_processed": rows_processed,
            "rows_inserted": rows_inserted,
            "rows_updated": rows_updated,
            "errors": errors,
        }

    # ---- CSV helpers -------------------------------------------------

    @staticmethod
    def _normalize_csv_row(raw: dict[str, Any]) -> dict[str, Any]:
        """Validate + coerce one CSV row. Raises Validation on a bad cell."""
        def _req(col: str) -> str:
            v = raw.get(col)
            if v is None or str(v).strip() == "":
                raise Validation(f"missing value for column {col!r}")
            return str(v).strip()

        email = _req("salesperson_email").lower()
        code = _req("service_offering_code")
        ps_raw = _req("period_start")
        pe_raw = _req("period_end")
        amt_raw = _req("bob_amount")
        currency = _req("currency").upper()

        try:
            period_start = date.fromisoformat(ps_raw)
            period_end = date.fromisoformat(pe_raw)
        except ValueError as exc:
            raise Validation(
                f"invalid date: {exc} (expected YYYY-MM-DD)",
            ) from exc
        if period_end < period_start:
            raise Validation(
                "period_end must be >= period_start",
            )
        try:
            bob_amount = Decimal(amt_raw)
        except (InvalidOperation, ValueError) as exc:
            raise Validation(
                f"invalid bob_amount {amt_raw!r}: {exc}",
            ) from exc
        if bob_amount < 0:
            raise Validation("bob_amount must be >= 0")
        if len(currency) != 3 or not currency.isalpha():
            raise Validation(
                f"currency must be a 3-letter ISO-4217 code, got {currency!r}",
            )
        return {
            "salesperson_email": email,
            "service_offering_code": code,
            "period_start": period_start,
            "period_end": period_end,
            "bob_amount": bob_amount,
            "currency": currency,
        }

    async def _resolve_user_by_email(
        self,
        email: str,
        *,
        cache: dict[str, Any],
    ):
        """Tenant-scoped email → user_id lookup. Caches negative hits
        too so a typo doesn't query the DB once per CSV row."""
        if email in cache:
            uid = cache[email]
            if uid is None:
                raise Validation(
                    f"no active user found for email {email!r} in this org",
                )
            return uid
        u = (await self.session.execute(
            select(User.id)
            .where(User.org_id == self.org_id)
            .where(User.email == email)
            .where(User.is_active.is_(True))
        )).scalar_one_or_none()
        cache[email] = u
        if u is None:
            raise Validation(
                f"no active user found for email {email!r} in this org",
            )
        return u

    async def _resolve_offering_by_code(
        self,
        code: str,
        *,
        cache: dict[str, Any],
    ):
        if code in cache:
            sid = cache[code]
            if sid is None:
                raise Validation(
                    f"no service offering with code {code!r} in this org",
                )
            return sid
        s = (await self.session.execute(
            select(ServiceOffering.id)
            .where(ServiceOffering.org_id == self.org_id)
            .where(ServiceOffering.code == code)
        )).scalar_one_or_none()
        cache[code] = s
        if s is None:
            raise Validation(
                f"no service offering with code {code!r} in this org",
            )
        return s

    async def _upsert_csv_row(
        self,
        *,
        period_start: date,
        period_end: date,
        salesperson_user_id,
        service_offering_id,
        bob_amount: Decimal,
        currency: str,
        source_reference: str,
    ) -> str:
        """Upsert a single CSV row into bob_snapshots. Returns
        'inserted' or 'updated'. Iron Rule 4 tenant filter on lookup."""
        existing = (await self.session.execute(
            select(BobSnapshot)
            .where(BobSnapshot.org_id == self.org_id)
            .where(BobSnapshot.period_start == period_start)
            .where(BobSnapshot.period_end == period_end)
            .where(BobSnapshot.salesperson_user_id == salesperson_user_id)
            .where(BobSnapshot.service_offering_id == service_offering_id)
            .where(BobSnapshot.source_reference == source_reference)
        )).scalar_one_or_none()
        now = datetime.now(UTC)
        if existing is not None:
            existing.bob_amount = bob_amount
            existing.currency = currency
            existing.snapshot_at = now
            existing.source_system = "manual_csv"
            return "updated"
        self.session.add(BobSnapshot(
            org_id=self.org_id,
            snapshot_at=now,
            period_start=period_start,
            period_end=period_end,
            salesperson_user_id=salesperson_user_id,
            service_offering_id=service_offering_id,
            bob_amount=bob_amount,
            currency=currency,
            source_system="manual_csv",
            source_reference=source_reference,
        ))
        return "inserted"

    async def push_closed_won(self, *, opportunity_id) -> dict[str, Any]:
        """StaffMind → Delivery feed: when an opportunity reaches Closed-Won
        (hard or provisional), push the artefact to Delivery so their
        MIS expects the revenue. Audit-logged. DegradedMode propagates
        — the caller (OpportunityService.close_won) handles graceful
        retry via Celery."""
        if self.actor.role not in (
            self.WRITER_ROLE, "exec", "org_admin", "super_admin",
            "sales_manager", "sales_ops",
        ):
            raise PermissionDenied(
                "Push to Delivery requires close-won-authorising role.",
            )
        from src.integrations import delivery_pmo
        from src.services.opportunity_service import OpportunityService
        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        from src.services.booked_amount import booked_amount

        _booked = booked_amount(opp)
        payload = {
            "org_id": str(self.org_id),
            "opportunity_id": str(opp.id),
            "opportunity_short_id": opp.short_id,
            "name": opp.name,
            # This payload describes a WON deal, so `tcv_amount` has always
            # MEANT "the revenue we booked" to the receiving MIS — it was just
            # inaccurate, because the only number available was the estimate.
            # Populating it from the resolver corrects the value without
            # changing the contract; the estimate is preserved beside it rather
            # than lost, and `amount_basis` tells Delivery whether they are
            # looking at an outcome or a stand-in.
            "tcv_amount": (
                str(_booked.amount) if _booked.amount is not None else None
            ),
            "tcv_currency": _booked.currency,
            "estimated_tcv_amount": (
                str(opp.tcv_amount) if opp.tcv_amount is not None else None
            ),
            "estimated_tcv_currency": opp.tcv_currency,
            "amount_basis": _booked.basis,
            "expected_close_date": (
                opp.expected_close_date.isoformat()
                if opp.expected_close_date else None
            ),
            "service_offering_id": str(opp.service_offering_id),
            "close_outcome": opp.close_outcome.value if opp.close_outcome else None,
            "closed_at": opp.close_outcome_at.isoformat() if opp.close_outcome_at else None,
        }
        result = await delivery_pmo.push_closed_won(payload=payload)
        await self.write_audit(
            action="bob.closed_won_pushed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"delivery_ack_id": result.get("delivery_ack_id")},
        )
        return result

    async def push_closed_won_adjustment(
        self,
        *,
        opportunity_id,
        down_size_event_id,
        original_tcv: Decimal,
        new_tcv: Decimal,
        currency: str,
        new_end_date=None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """V&R Table 9 row 9 (FR-T-09) — StaffMind → Delivery feed: when a
        closed-won engagement is downsized post-close, push a
        delta-adjustment row so the Delivery PMO MIS retrofits BoB and
        the run-rate / forecast automatically.

        The payload references the original opportunity AND the
        ``DownSizeEvent`` row so Delivery can correlate the correction
        with the original close-won record (idempotent via
        ``down_size_event_id``). Audit-logged. DegradedMode propagates —
        the caller swallows + queues for retry (Iron Rule 8).
        """
        if self.actor.role not in (
            self.WRITER_ROLE, "exec", "org_admin", "super_admin",
            "sales_manager", "sales_ops",
        ):
            raise PermissionDenied(
                "Push adjustment to Delivery requires close-won-authorising role.",
            )
        from src.integrations import delivery_pmo
        from src.services.opportunity_service import OpportunityService
        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        delta = original_tcv - new_tcv  # positive = scope reduction
        payload = {
            "org_id": str(self.org_id),
            "opportunity_id": str(opp.id),
            "opportunity_short_id": opp.short_id,
            "name": opp.name,
            "adjustment_type": "down_size",
            "down_size_event_id": str(down_size_event_id),
            "original_tcv": str(original_tcv),
            "new_tcv": str(new_tcv),
            "delta_tcv": str(delta),  # subtractive — Delivery applies as -delta
            "tcv_currency": currency,
            "new_end_date": new_end_date.isoformat() if new_end_date else None,
            "service_offering_id": str(opp.service_offering_id),
            "close_outcome": opp.close_outcome.value if opp.close_outcome else None,
            "reason": reason,
        }
        result = await delivery_pmo.push_closed_won(payload=payload)
        await self.write_audit(
            action="bob.closed_won_adjustment_pushed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "down_size_event_id": str(down_size_event_id),
                "delta_tcv": str(delta),
                "delivery_ack_id": result.get("delivery_ack_id"),
            },
        )
        return result
