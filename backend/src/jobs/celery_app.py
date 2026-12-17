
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
        "schedule": crontab(minute=7),
    },
    "scan-stale-stages-hourly": {
        "task": "src.jobs.tasks.scan_stale_stages_all_orgs",
        "schedule": crontab(minute=17),
    },
    "retry-pending-teams-channels-every-5min": {
        "task": "src.jobs.tasks.retry_pending_teams_channels_all_orgs",
        "schedule": 300.0,
    },
    "forecast-drift-watchdog-nightly": {
        "task": "src.jobs.tasks.forecast_drift_watchdog_all_orgs",
        "schedule": crontab(hour=2, minute=33),
    },
    "tenant-integrity-sweep-nightly": {
        "task": "src.jobs.tasks.tenant_integrity_sweep",
        "schedule": crontab(hour=3, minute=11),
    },
    "approval-sla-lifecycle-hourly": {
        "task": "src.jobs.tasks.approval_sla_lifecycle",
        "schedule": crontab(minute=41),
    },
    "sweep-pending-transcripts-every-15min": {
        "task": "src.jobs.tasks.sweep_pending_transcripts",
        "schedule": 900.0,
    },
    "revenue-snapshot-daily": {
        "task": "src.jobs.tasks.snapshot_revenue_all_orgs",
        "schedule": crontab(hour=4, minute=45),
    },
    "research-watch": {
        "task": "src.jobs.tasks.research_watch_all_orgs",
        "schedule": crontab(minute=20, hour=f"*/{_cfg.RESEARCH_WATCH_EVERY_HOURS}"),
    },
    "autonomous-ops-nightly": {
        "task": "src.jobs.tasks.autonomous_ops_nightly_all_orgs",
        "schedule": crontab(hour=5, minute=15),
    },
    "bob-snapshot-refresh-nightly": {
        "task": "src.jobs.tasks.bob_snapshot_refresh_all_orgs",
        "schedule": crontab(hour=3, minute=15),
    },
    "claim-status-refresh-every-30-min": {
        "task": "src.jobs.tasks.claim_status_refresh_all_orgs",
        "schedule": 1800.0,
    },
    "fx-rate-refresh-daily": {
        "task": "src.jobs.tasks.fx_rate_refresh",
        "schedule": crontab(hour=4, minute=5),
    },
    "scan-action-item-reminders-daily": {
        "task": "src.jobs.tasks.scan_action_item_reminders",
        "schedule": crontab(hour=8, minute=0),
    },
    "public-shame-weekly": {
        "task": "src.jobs.tasks.scan_public_shame",
        "schedule": crontab(hour=9, minute=0, day_of_week="monday"),
    },
    "sweep-abandoned-document-uploads-hourly": {
        "task": "src.jobs.tasks.sweep_abandoned_document_uploads",
        "schedule": crontab(minute=52),
    },
    "dispatch-digests-hourly": {
        "task": "src.jobs.tasks.dispatch_digests_all_orgs",
        "schedule": crontab(minute=42),
    },
}
