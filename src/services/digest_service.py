"""FR-R-17 — Email digest service.

Renders + dispatches scheduled digests (currently `sales_leader_weekly`).
Uses the org's email integration config (FR-EI-01) for SMTP host/from
address. When no SMTP is configured we log the rendered body and skip
the send — useful in dev where the org just captures intent, not creds.

Subscription scheduling:
  - day_of_week (0=Mon..6=Sun) + local_hour + user_timezone → due window
  - last_sent_at gates re-dispatch within the same local day
  - Beat task `dispatch_digests_all_orgs` polls hourly
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.digest_subscription import DIGEST_TYPES, DigestSubscription
from src.models.organization import Organization
from src.models.user import User
from src.services.base import TenantScopedService, humanize_role

log = logging.getLogger(__name__)


class DigestService(TenantScopedService):

    # Roles permitted to subscribe OTHER users to a digest. Self-serve
    # (upsert for the actor) is open to every authenticated role.
    _BULK_SUBSCRIBE_ROLES = frozenset({
        "sales_manager", "exec", "org_admin", "super_admin",
    })

    # ── Subscription CRUD ────────────────────────────────────────────────

    async def upsert_subscription(
        self,
        *,
        digest_type: str,
        day_of_week: int | None,
        local_hour: int,
        user_timezone: str,
        is_active: bool = True,
    ) -> DigestSubscription:
        """Create or update the current user's subscription for this digest."""
        if digest_type not in DIGEST_TYPES:
            raise Validation(f"Unknown digest_type {digest_type!r}.")
        if day_of_week is not None and not (0 <= day_of_week <= 6):
            raise Validation("day_of_week must be 0–6 (Mon=0) or null for daily.")
        if not (0 <= local_hour <= 23):
            raise Validation("local_hour must be 0–23.")
        try:
            ZoneInfo(user_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise Validation(f"Unknown timezone {user_timezone!r}.")

        existing = (
            await self.session.execute(
                select(DigestSubscription)
                # Scoped in Phase 12 so this lookup matches the constraint it
                # is standing in for: `uq_digest_sub_user_type` now carries
                # `org_id`, and a select-then-branch upsert that searches more
                # widely than its uniqueness rule is how duplicates appear.
                .where(DigestSubscription.org_id == self.org_id)
                .where(DigestSubscription.user_id == self.actor.user_id)
                .where(DigestSubscription.digest_type == digest_type)
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = DigestSubscription(
                org_id=self.org_id,
                user_id=self.actor.user_id,
                digest_type=digest_type,
                day_of_week=day_of_week,
                local_hour=local_hour,
                user_timezone=user_timezone,
                is_active=is_active,
            )
            self.session.add(existing)
        else:
            existing.day_of_week = day_of_week
            existing.local_hour = local_hour
            existing.user_timezone = user_timezone
            existing.is_active = is_active
        await self.session.flush()
        await self.write_audit(
            action="digest.subscription_upserted",
            entity_type="digest_subscriptions",
            entity_id=existing.id,
            context={
                "digest_type": digest_type,
                "day_of_week": day_of_week,
                "local_hour": local_hour,
                "tz": user_timezone,
                "active": is_active,
            },
        )
        return existing

    async def list_my_subscriptions(self) -> list[DigestSubscription]:
        rows = (
            await self.session.execute(
                select(DigestSubscription)
                .where(DigestSubscription.user_id == self.actor.user_id)
            )
        ).scalars().all()
        return list(rows)

    async def unsubscribe(self, sub_id: uuid.UUID) -> None:
        # Admins can unsubscribe any user; everyone else only themselves.
        stmt = (
            select(DigestSubscription)
            .where(DigestSubscription.org_id == self.org_id)
            .where(DigestSubscription.id == sub_id)
        )
        if self.actor.role not in self._BULK_SUBSCRIBE_ROLES:
            stmt = stmt.where(DigestSubscription.user_id == self.actor.user_id)
        sub = (await self.session.execute(stmt)).scalar_one_or_none()
        if sub is None:
            raise NotFound("Subscription not found.")
        await self.session.delete(sub)
        await self.write_audit(
            action="digest.subscription_removed",
            entity_type="digest_subscriptions",
            entity_id=sub_id,
            context={"target_user_id": str(sub.user_id)},
        )

    async def bulk_subscribe(
        self,
        *,
        target_user_ids: list[uuid.UUID],
        digest_type: str,
        day_of_week: int | None,
        local_hour: int,
        user_timezone: str,
    ) -> dict[str, int]:
        """Admin-driven bulk subscribe: upsert a digest subscription for
        each listed user. Role-gated to sales_manager+ (see
        `_BULK_SUBSCRIBE_ROLES`). All target users must be in the same org
        as the actor; out-of-tenant ids are silently skipped (no leak via
        affected count).
        """
        if self.actor.role not in self._BULK_SUBSCRIBE_ROLES:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to subscribe other users.",
                details={"required": sorted(self._BULK_SUBSCRIBE_ROLES)},
            )
        # Validate the cadence inputs once (instead of per-user inside the loop).
        if digest_type not in DIGEST_TYPES:
            raise Validation(f"Unknown digest_type {digest_type!r}.")
        if day_of_week is not None and not (0 <= day_of_week <= 6):
            raise Validation("day_of_week must be 0–6 or null for daily.")
        if not (0 <= local_hour <= 23):
            raise Validation("local_hour must be 0–23.")
        try:
            ZoneInfo(user_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise Validation(f"Unknown timezone {user_timezone!r}.")
        if not target_user_ids:
            return {"created": 0, "updated": 0, "skipped": 0}

        # Verify each target user exists in this org. Use one SELECT to
        # filter down to tenant-resident ids; anything else is skipped.
        valid_ids = set(
            (await self.session.execute(
                select(User.id)
                .where(User.org_id == self.org_id)
                .where(User.id.in_(target_user_ids))
                .where(User.is_active.is_(True))
            )).scalars().all()
        )
        skipped = len(target_user_ids) - len(valid_ids)
        if not valid_ids:
            return {"created": 0, "updated": 0, "skipped": skipped}

        # Pull any existing rows in one query to decide upsert vs insert.
        existing_rows = (
            await self.session.execute(
                select(DigestSubscription)
                .where(DigestSubscription.org_id == self.org_id)
                .where(DigestSubscription.digest_type == digest_type)
                .where(DigestSubscription.user_id.in_(list(valid_ids)))
            )
        ).scalars().all()
        existing_by_user = {row.user_id: row for row in existing_rows}

        created = 0
        updated = 0
        for uid in valid_ids:
            row = existing_by_user.get(uid)
            if row is None:
                self.session.add(DigestSubscription(
                    org_id=self.org_id,
                    user_id=uid,
                    digest_type=digest_type,
                    day_of_week=day_of_week,
                    local_hour=local_hour,
                    user_timezone=user_timezone,
                    is_active=True,
                ))
                created += 1
            else:
                row.day_of_week = day_of_week
                row.local_hour = local_hour
                row.user_timezone = user_timezone
                row.is_active = True
                updated += 1

        await self.session.flush()
        await self.write_audit(
            action="digest.bulk_subscribed",
            entity_type="digest_subscriptions",
            entity_id=None,
            context={
                "digest_type": digest_type,
                "created": created,
                "updated": updated,
                "skipped": skipped,
                "target_count": len(target_user_ids),
            },
        )
        return {"created": created, "updated": updated, "skipped": skipped}

    async def list_org_subscriptions(self, *, digest_type: str | None = None) -> list[DigestSubscription]:
        """Admin view of every subscription in the org. Used by the
        admin panel on the Digests page so leaders can see who's
        subscribed before pushing changes."""
        if self.actor.role not in self._BULK_SUBSCRIBE_ROLES:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role cannot list org-wide subscriptions.",
                details={"required": sorted(self._BULK_SUBSCRIBE_ROLES)},
            )
        stmt = (
            select(DigestSubscription)
            .where(DigestSubscription.org_id == self.org_id)
            .order_by(DigestSubscription.user_id.asc())
        )
        if digest_type:
            stmt = stmt.where(DigestSubscription.digest_type == digest_type)
        return list((await self.session.execute(stmt)).scalars().all())

    # ── Render + send ────────────────────────────────────────────────────

    async def send_now(self, *, digest_type: str, to_email: str | None = None) -> dict[str, Any]:
        """Render + send a digest immediately to the current actor (or to
        the override address). Returns the rendered subject + body for
        verification."""
        if digest_type not in DIGEST_TYPES:
            raise Validation(f"Unknown digest_type {digest_type!r}.")
        if self.actor.is_restricted_partner:
            raise PermissionDenied("Restricted partners cannot send digests.")
        # An arbitrary to_email is an exfiltration channel (the digest
        # carries target/won/pipeline/gap on the org's own SMTP relay) —
        # override addresses are manager+ only; everyone else sends to
        # their own inbox.
        if to_email and self.actor.role not in self._BULK_SUBSCRIBE_ROLES:
            raise PermissionDenied(
                "Sending a digest to another address requires sales_manager "
                "or above.",
            )
        recipient_email = to_email
        if not recipient_email:
            user = (
                await self.session.execute(
                    select(User).where(User.id == self.actor.user_id)
                )
            ).scalar_one_or_none()
            if user is None:
                raise NotFound("Current user not found.")
            recipient_email = user.email
        rendered = await self._render_digest(digest_type)
        sent = await self._send_email(
            to_email=recipient_email,
            subject=rendered["subject"],
            html_body=rendered["html"],
            text_body=rendered["text"],
        )
        await self.write_audit(
            action="digest.sent_manual",
            entity_type="digest_subscriptions",
            entity_id=None,
            context={
                "digest_type": digest_type,
                "to_email": recipient_email,
                "smtp_status": sent,
            },
        )
        return {
            "subject": rendered["subject"],
            "html_preview": rendered["html"][:1500],
            "smtp_status": sent,
            "to": recipient_email,
        }

    async def _render_digest(self, digest_type: str) -> dict[str, str]:
        """Compose the digest body. For `sales_leader_weekly` we read the
        same data the dashboard uses (bob-cockpit) and produce a compact
        HTML + plain-text version."""
        if digest_type == "sales_leader_weekly":
            return await self._render_sales_leader_weekly()
        raise Validation(f"No renderer for digest_type {digest_type!r}.")

    async def _render_sales_leader_weekly(self) -> dict[str, str]:
        """Pull pipeline/forecast numbers from `ForecastService.cumulative_forecast`
        (the same call backing /reports/bob-cockpit) and lay them out as a
        clean HTML email. Falls back to a 'data unavailable' note if the
        service errors — the digest never blocks on missing data."""
        from src.services.target_forecast_service import ForecastService

        org_name = (
            await self.session.execute(
                select(Organization.name).where(Organization.id == self.org_id)
            )
        ).scalar_one_or_none() or "your organisation"

        # Gather data — fall back to None on error so the renderer keeps going.
        cum: dict[str, Any] | None = None
        try:
            fcst = ForecastService(self.session, self.actor)
            cum = await fcst.cumulative_forecast(fiscal_year=datetime.now(UTC).year)
        except Exception as exc:
            log.warning("digest.cumulative_forecast_failed: %s", exc)

        now = datetime.now(UTC)
        # The platform's one date convention — the subject, the body and any
        # document attached to a message must never print the same day three
        # different ways.
        from src.services.quote_pdf import fmt_date

        subject = f"Weekly pipeline digest — {fmt_date(now.date())} — {org_name}"

        # Plain text fallback — used by any client that can't render HTML.
        text_lines = [
            f"Weekly pipeline digest — {fmt_date(now.date())}",
            f"Organisation: {org_name}",
            "",
        ]
        if cum:
            reporting = str(cum.get("reporting_currency") or "")
            forecast = _fmt_money(cum.get("in_pipeline_weighted"), reporting)
            gap = _fmt_money(cum.get("gap"), reporting)
            coverage = _coverage_label(cum)
            text_lines += [
                f"Target:            {_fmt_money(cum.get('target'), reporting)}",
                f"Won to date:       {_fmt_money(cum.get('won_to_date'), reporting)}",
                f"Pipeline-weighted: {forecast}",
                f"Gap to target:     {gap}",
                f"Pipeline coverage: {coverage}",
            ]
        else:
            text_lines.append("Forecast data unavailable this week. Check the dashboard for live numbers.")
        text_lines += [
            "",
            "Open the Sales Leader Dashboard for the full view.",
            "(You can update or pause this digest in Settings → Notifications.)",
        ]
        text_body = "\n".join(text_lines)

        # A FRAGMENT, wrapped by the shared shell — the digest used to build
        # its own complete <html> document, so it was the one message that did
        # not look like the rest of the product: no brand header, no
        # [LOCAL TEST] badge, its own fonts and its own date format.
        from src.notifications.templates import wrap
        from src.services.quote_pdf import fmt_date

        body_html = (
            f'<p style="margin:0 0 4px;font-size:20px;font-weight:600;'
            f'color:#1F2937">Weekly pipeline digest</p>'
            f'<p style="margin:0 0 18px;color:#6B7280;font-size:13px">'
            f'{fmt_date(now.date())} &middot; {org_name}</p>'
            + (_cumulative_summary_html(cum) if cum else
               '<p style="margin:0;color:#B91C1C">Forecast data unavailable '
               'this week.</p>')
            + '<p style="margin:24px 0 0;color:#6B7280;font-size:12px">'
              'You can update or pause this digest in Settings &rarr; '
              'Notifications.</p>'
        )
        html = wrap(title=subject, body_html=body_html)
        return {"subject": subject, "html": html, "text": text_body}

    async def _send_email(
        self, *, to_email: str, subject: str, html_body: str, text_body: str,
    ) -> str:
        """Send a digest through the ONE outbound exit (EmailService).

        This method used to be a SECOND, complete SMTP implementation: its own
        MIME building, its own connection, its own STARTTLS and password
        decryption, reading per-org settings while every other flow read env.
        Two implementations meant two silent failure modes — a proposal
        "sent" into a local catcher while a digest returned
        "skipped_no_config" — and the live-data redirect protected only one of
        them. Now both share one resolver, one audit trail and one safety net.

        Returns the same status strings the callers already log, so nothing
        upstream changes: "sent", "captured_locally" or "failed:<reason>".
        """
        from src.services.email_service import EmailService

        try:
            outcome = await EmailService(self.session, self.actor).send(
                to_address=to_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                purpose="digest",
                entity_type="organizations",
                entity_id=self.org_id,
            )
        except Exception as exc:  # - a digest never breaks a run
            # Digests are best-effort by design: one unreachable relay must
            # not stall the nightly sweep for every other subscriber.
            log.warning("digest.send_failed: %s", str(exc)[:200])
            return f"failed:{type(exc).__name__}"
        return "sent" if outcome.delivered else "captured_locally"

    # ── Beat task entry point ────────────────────────────────────────────

    @staticmethod
    async def dispatch_due_subscriptions(
        session: Any,
        *,
        now_utc: datetime,
        org_id: uuid.UUID | None = None,
    ) -> dict[str, int]:
        """Walk active subscriptions and send those whose local-time window
        matches `now_utc`. Returns counts for observability.

        Called both by:
          - the Celery beat task (`org_id=None` — walks every tenant), and
          - the admin verify endpoint (`org_id=actor.org_id` — single-tenant
            so a force-fire from one org can't reach another's subscribers).
        """
        from src.models.user import User as _User
        from src.services.base import ActorContext

        counts = {"considered": 0, "sent": 0, "skipped": 0, "errors": 0}
        stmt = (
            select(DigestSubscription, _User)
            # The org equality is part of the JOIN, not an afterthought: this
            # is the one query in the system that deliberately spans tenants
            # (org_id=None from the beat task), and the actor below is built
            # from `user.org_id`. Without it, a subscription whose org_id
            # disagrees with its user's would render and send under the USER's
            # org — one tenant's digest assembled from another's subscription.
            # Harmless while one org exists; a cross-tenant read the moment
            # there are two. (M-4)
            .join(
                _User,
                (_User.id == DigestSubscription.user_id)
                & (_User.org_id == DigestSubscription.org_id),
            )
            .where(DigestSubscription.is_active.is_(True))
            .where(_User.is_active.is_(True))
        )
        if org_id is not None:
            stmt = stmt.where(DigestSubscription.org_id == org_id)
        rows = (await session.execute(stmt)).all()
        for sub, user in rows:
            counts["considered"] += 1
            try:
                tz = ZoneInfo(sub.user_timezone or "UTC")
            except Exception:
                tz = ZoneInfo("UTC")
            local_now = now_utc.astimezone(tz)
            # Day-of-week match (Mon=0 in Python's weekday()).
            if sub.day_of_week is not None and local_now.weekday() != sub.day_of_week:
                counts["skipped"] += 1
                continue
            # Hour match — beat runs hourly so we only need to be in the
            # right hour, not the right minute.
            if local_now.hour != sub.local_hour:
                counts["skipped"] += 1
                continue
            # Don't re-send within the same local day.
            if sub.last_sent_at:
                last_local = sub.last_sent_at.astimezone(tz)
                if (
                    last_local.year == local_now.year
                    and last_local.month == local_now.month
                    and last_local.day == local_now.day
                ):
                    counts["skipped"] += 1
                    continue
            try:
                # Build a service for this user, in their org.
                actor = ActorContext(
                    org_id=user.org_id,
                    user_id=user.id,
                    role=user.role.value if hasattr(user.role, "value") else str(user.role),
                    region_id=user.region_id,
                    is_restricted_partner=bool(user.is_restricted_partner),
                )
                svc = DigestService(session, actor)
                rendered = await svc._render_digest(sub.digest_type)
                await svc._send_email(
                    to_email=user.email,
                    subject=rendered["subject"],
                    html_body=rendered["html"],
                    text_body=rendered["text"],
                )
                sub.last_sent_at = now_utc
                counts["sent"] += 1
            except Exception as exc:
                log.exception("digest.dispatch_failed user=%s err=%s", user.id, exc)
                counts["errors"] += 1
        await session.flush()
        return counts


# ── Helpers (module-level, used by the inline HTML renderer) ────────────

def _coverage_label(c: dict[str, Any]) -> str:
    """§I #8 — render the Formula Library's coverage (weighted pipeline ÷
    remaining gap) from the cumulative_forecast payload VERBATIM. The old
    inline pipeline÷target ratio contradicted the BoB cockpit weekly, to
    the exact audience the one-brain law protects. None means "not
    meaningful" (no target / target met) — rendered honestly as an em-dash.
    """
    cov = c.get("coverage")
    if cov is None:
        return "—"
    try:
        return f"{Decimal(str(cov)):.2f}x"
    except Exception:
        return "—"


def _fmt_money(value: Any, currency: str = "") -> str:
    """`USD 7,544,221.90` — a bare 7544221.90 is not a number anyone reads.

    Formatting only: the value itself comes from the Formula Library, and
    nothing here recomputes it.
    """
    from decimal import Decimal, InvalidOperation

    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError):
        return str(value)
    return f"{currency + ' ' if currency else ''}{amount:,.2f}"


def _cumulative_summary_html(c: dict[str, Any]) -> str:
    """Render the cumulative_forecast() payload as a 3-up KPI strip."""
    currency = str(c.get("reporting_currency") or "")
    tiles = [
        ("Target", _fmt_money(c.get("target"), currency)),
        ("Won to date", _fmt_money(c.get("won_to_date"), currency)),
        ("Coverage", _coverage_label(c)),
    ]
    cells = ('<td style="width:10px;font-size:0">&nbsp;</td>').join(
        f'<td width="33%" valign="top" style="padding:10px 12px;background:#F8FAFC;'
        f'border:1px solid #E5E7EB;border-radius:6px">'
        f'<div style="font-size:11px;color:#6B7280;line-height:16px">{label}</div>'
        f'<div style="font-size:17px;font-weight:600;color:#1F2937;'
        f'line-height:24px;mso-line-height-rule:exactly">{value}</div></td>'
        for label, value in tiles
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"'
        ' border="0" style="border-collapse:separate;margin:8px 0 0">'
        f"<tr>{cells}</tr></table>"
    )
