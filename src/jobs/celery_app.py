"""Celery app + beat schedule.

Spec: FR-L-09, FR-N-03, FR-N-06.

Workers:
  * `dispatch_notifications`      — every 30 s — drain pending notifications
  * `scan_stale_leads`            — every 1 h — emit notifications for leads
                                    whose owner has not touched them within
                                    `STALE_LEAD_SLA_DAYS`.
  * `scan_stale_stages`           — every 1 h — emit notifications for
                                    opportunities stuck > stage SLA.
  * `retry_pending_teams_channels`— every 5 min — pick up opportunities that
                                    entered Developing but whose Teams
                                    channel auto-create deferred (Iron Rule 8
                                    queued retry).

Multi-tenant: each task iterates orgs and runs scoped per-tenant. Iron
Rule 4 enforced at the actor construction inside the per-tenant loop.
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from src.core.config import get_settings

_cfg = get_settings()

celery_app = Celery(
    "staffmind",
    broker=_cfg.REDIS_URL,
    backend=_cfg.REDIS_URL,
    include=["src.jobs.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_default_retry_delay=30,
    task_default_max_retries=3,
    timezone="UTC",
    enable_utc=True,
)

celery_app.conf.beat_schedule = {
    "dispatch-notifications-every-30s": {
        "task": "src.jobs.tasks.dispatch_pending_notifications_all_orgs",
        "schedule": 30.0,
    },
    "scan-stale-leads-hourly": {
        "task": "src.jobs.tasks.scan_stale_leads_all_orgs",
        "schedule": crontab(minute=7),  # every hour at :07
    },
    "scan-stale-stages-hourly": {
        "task": "src.jobs.tasks.scan_stale_stages_all_orgs",
        "schedule": crontab(minute=17),  # every hour at :17
    },
    "retry-pending-teams-channels-every-5min": {
        "task": "src.jobs.tasks.retry_pending_teams_channels_all_orgs",
        "schedule": 300.0,
    },
    "forecast-drift-watchdog-nightly": {
        # P1-M-4 closure: detect opportunities whose materialised forecast
        # row drifted from the recomputed value (e.g. a manual DB tweak
        # bypassed _upsert_forecast). Emits a Teams notification to the
        # opportunity owner + ops.
        "task": "src.jobs.tasks.forecast_drift_watchdog_all_orgs",
        "schedule": crontab(hour=2, minute=33),  # nightly at 02:33 UTC
    },
    "tenant-integrity-sweep-nightly": {
        # H-12's compensating control. 83 cross-row relationships still have
        # no composite key, so nothing in the database stops a record pointing
        # at another tenant's parent — this is what notices.
        #
        # 03:11 is deliberately off the hour and clear of the 02:33 forecast
        # watchdog and the 04:45 snapshot: it reads every tenant table in the
        # schema, and sharing a minute with a writer would make both slower
        # and the sweep's result harder to trust.
        "task": "src.jobs.tasks.tenant_integrity_sweep",
        "schedule": crontab(hour=3, minute=11),  # nightly at 03:11 UTC
    },
    "approval-sla-lifecycle-hourly": {
        # CTO-REVIEW-V1 M-1 — 004 §5.2: overdue approvals escalate once,
        # then EXPIRE (fail closed) at 2x SLA. No zombie approvals.
        "task": "src.jobs.tasks.approval_sla_lifecycle",
        "schedule": crontab(minute=41),
    },
    "sweep-pending-transcripts-every-15min": {
        # CTO-REVIEW-V1 H-11 — re-enqueue transcripts whose best-effort
        # webhook hand-off was dropped, so a broker blip never strands a
        # meeting unprocessed (006 §10 no-silent-failures).
        "task": "src.jobs.tasks.sweep_pending_transcripts",
        "schedule": 900.0,
    },
    "revenue-snapshot-daily": {
        # MISSION-006 — the RD §G.3 snapshot cadence: one review + photo of
        # each org's book per day (the 'what changed' time machine). This is
        # the designed snapshot mechanism, not change-polling.
        "task": "src.jobs.tasks.snapshot_revenue_all_orgs",
        "schedule": crontab(hour=4, minute=45),
    },
    "research-watch": {
        # The Researcher's watch: filings, newsroom feeds and the news for every
        # watched company. The cadence is operator config, never shown to users.
        "task": "src.jobs.tasks.research_watch_all_orgs",
        "schedule": crontab(minute=20, hour=f"*/{_cfg.RESEARCH_WATCH_EVERY_HOURS}"),
    },
    "autonomous-ops-nightly": {
        # MVP-5 — Autonomous Revenue Operations: the nightly operating cycle,
        # AFTER the revenue snapshot (04:45) so it reads a fresh book. Composes
        # the specialists, escalates by policy, persists the cycle memory, and
        # routes escalations to the right people while humans sleep.
        "task": "src.jobs.tasks.autonomous_ops_nightly_all_orgs",
        "schedule": crontab(hour=5, minute=15),
    },
    "bob-snapshot-refresh-nightly": {
        # Phase 4 — pull the BoB snapshot from Delivery PMO MIS nightly
        # so the Forecast view shows current numbers. Iron Rule 3: only
        # the delivery_pmo_system actor writes bob_snapshots.
        "task": "src.jobs.tasks.bob_snapshot_refresh_all_orgs",
        "schedule": crontab(hour=3, minute=15),
    },
    "claim-status-refresh-every-30-min": {
        # Phase 4 — pull NDA/MSA/SOW status from Claim for every active
        # opportunity. Iron Rule 2: Claim is SoT for contracts; StaffMind is
        # read-mostly.
        "task": "src.jobs.tasks.claim_status_refresh_all_orgs",
        "schedule": 1800.0,
    },
    "fx-rate-refresh-daily": {
        # Phase 4 — refresh FX rates once a day; multi-currency roll-up
        # consumes this (FR-R-10).
        "task": "src.jobs.tasks.fx_rate_refresh",
        "schedule": crontab(hour=4, minute=5),
    },
    "scan-action-item-reminders-daily": {
        # Phase 5 — FR-AN-05 — V&R §8.10 — daily action-item reminders.
        # Walks every OPEN action item whose due_date is within
        # {today-1, today, today+1, today+2} and emits a Teams ping per
        # item. Idempotent via per-(item, day_offset) Redis dedup.
        "task": "src.jobs.tasks.scan_action_item_reminders",
        "schedule": crontab(hour=8, minute=0),  # daily at 08:00 UTC
    },
    "public-shame-weekly": {
        # FR-N-06 — V&R §8.11 — weekly public-shame broadcast for opps
        # whose stage_changed_at is older than the per-stage SLA. Wired
        # to `scan_public_shame` which fans out via NotificationService.
        "task": "src.jobs.tasks.scan_public_shame",
        "schedule": crontab(hour=9, minute=0, day_of_week="monday"),
    },
    "sweep-abandoned-document-uploads-hourly": {
        # Document Management — compensating cleanup: PENDING_UPLOAD documents
        # whose direct-to-blob upload never completed are marked FAILED and
        # their orphan blob best-effort deleted (TTL: DOCUMENT_ABANDONED_
        # UPLOAD_TTL_MINUTES). No-silent-failures (006 §10).
        "task": "src.jobs.tasks.sweep_abandoned_document_uploads",
        "schedule": crontab(minute=52),
    },
    "dispatch-digests-hourly": {
        # FR-R-17 — scheduled email digests. Runs at :42 every hour; the
        # service decides which subscriptions are due based on the user's
        # day_of_week + local_hour + timezone, gated by last_sent_at so we
        # don't re-send within the same local day.
        "task": "src.jobs.tasks.dispatch_digests_all_orgs",
        "schedule": crontab(minute=42),
    },
}
